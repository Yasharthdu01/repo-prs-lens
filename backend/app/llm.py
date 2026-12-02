"""Thin client for any OpenAI-compatible chat completions API.

Why not a vendor SDK: one HTTP shape works with OpenAI, Gemini (OpenAI-compatible endpoint), Groq,
OpenRouter and local Ollama, so the provider is just configuration. Every call is recorded in
`llm_calls` for cost tracking, the metrics page and the daily spend cap.
"""

from __future__ import annotations

import json
import random
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from datetime import time as dtime
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from app.config import Settings, get_settings
from app.db import session_scope
from app.models import LlmCall

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    pass


class SpendCapExceeded(LLMError):
    pass


@dataclass
class Usage:
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cost_usd += other.cost_usd
        self.latency_ms += other.latency_ms
        self.model = other.model or self.model


@dataclass
class StreamHandle:
    """Iterate `chunks`; `usage` is complete once the iterator is exhausted."""

    chunks: Iterator[str]
    usage: Usage = field(default_factory=Usage)


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def extract_json(text: str) -> dict:
    """Parse a JSON object from model output, tolerating ``` fences or prose around it."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise
        value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise json.JSONDecodeError("expected a JSON object", text, 0)
    return value


class LLMClient:
    def __init__(self, settings: Settings | None = None):
        self.s = settings or get_settings()
        self._http = httpx.Client(timeout=self.s.llm_timeout_s)

    # ---------- public API ----------

    def chat(
        self,
        messages: list[dict],
        *,
        purpose: str,
        model: str | None = None,
        json_mode: bool = False,
        max_tokens: int = 1200,
        repo_id: int | None = None,
    ) -> tuple[str, Usage]:
        model = model or self.s.llm_model_strong
        self._check_spend_cap()
        started = time.monotonic()
        try:
            if self.s.llm_provider == "fake":
                from app.llm_fake import fake_respond

                text = fake_respond(purpose, messages)
                usage = self._usage(model, _prompt_tokens(messages), estimate_tokens(text), started)
            else:
                text, usage = self._openai_chat(messages, model, json_mode, max_tokens, started)
        except Exception:
            self._record(purpose, Usage(model=model, latency_ms=_ms(started)), repo_id, ok=False)
            raise
        self._record(purpose, usage, repo_id)
        return text, usage

    def chat_json(self, messages: list[dict], schema: type[T], **kwargs) -> tuple[T, Usage]:
        """Ask for JSON matching `schema`; one repair attempt if the model returns invalid JSON."""
        total = Usage()
        text, usage = self.chat(messages, json_mode=self.s.llm_json_mode, **kwargs)
        total.add(usage)
        try:
            return schema.model_validate(extract_json(text)), total
        except (json.JSONDecodeError, ValidationError) as err:
            repair = messages + [
                {"role": "assistant", "content": text[:4000]},
                {
                    "role": "user",
                    "content": f"That was not valid JSON for the required schema ({str(err)[:300]}). "
                    "Reply with only the corrected JSON object.",
                },
            ]
            text, usage = self.chat(repair, json_mode=self.s.llm_json_mode, **kwargs)
            total.add(usage)
            try:
                return schema.model_validate(extract_json(text)), total
            except (json.JSONDecodeError, ValidationError) as err2:
                raise LLMError(f"Model returned invalid JSON twice: {err2}") from err2

    def stream(
        self,
        messages: list[dict],
        *,
        purpose: str,
        model: str | None = None,
        max_tokens: int = 1200,
        repo_id: int | None = None,
    ) -> StreamHandle:
        model = model or self.s.llm_model_strong
        self._check_spend_cap()
        handle = StreamHandle(chunks=iter(()))

        def gen() -> Iterator[str]:
            started = time.monotonic()
            parts: list[str] = []
            usage_in = usage_out = None
            try:
                if self.s.llm_provider == "fake":
                    from app.llm_fake import fake_respond

                    for word in re.findall(r"\S+\s*", fake_respond(purpose, messages)):
                        parts.append(word)
                        yield word
                else:
                    for piece, u_in, u_out in self._openai_stream(messages, model, max_tokens):
                        if piece:
                            parts.append(piece)
                            yield piece
                        if u_in is not None:
                            usage_in, usage_out = u_in, u_out
            except Exception:
                self._record(purpose, Usage(model=model, latency_ms=_ms(started)), repo_id, ok=False)
                raise
            text = "".join(parts)
            usage = self._usage(
                model,
                usage_in if usage_in is not None else _prompt_tokens(messages),
                usage_out if usage_out is not None else estimate_tokens(text),
                started,
            )
            handle.usage.add(usage)
            self._record(purpose, usage, repo_id)

        handle.chunks = gen()
        return handle

    # ---------- OpenAI-compatible transport ----------

    def _headers(self) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.s.llm_api_key:
            headers["Authorization"] = f"Bearer {self.s.llm_api_key}"
        return headers

    def _openai_chat(self, messages, model, json_mode, max_tokens, started) -> tuple[str, Usage]:
        body: dict = {"model": model, "messages": messages, "temperature": 0.2, "max_tokens": max_tokens}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        data = self._post_with_retry(body)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as err:
            raise LLMError(f"Unexpected LLM response shape: {str(data)[:300]}") from err
        usage = data.get("usage") or {}
        return text, self._usage(
            model,
            usage.get("prompt_tokens") or _prompt_tokens(messages),
            usage.get("completion_tokens") or estimate_tokens(text),
            started,
        )

    def _post_with_retry(self, body: dict, attempts: int = 5) -> dict:
        """Retry timeouts, 429 rate limits and 5xx with backoff. Free LLM tiers rate-limit hard."""
        url = self.s.llm_base_url.rstrip("/") + "/chat/completions"
        for attempt in range(attempts):
            wait = min(30.0, 2.0 ** (attempt + 1)) + random.random()
            try:
                resp = self._http.post(url, headers=self._headers(), json=body)
            except httpx.TransportError as err:
                if attempt == attempts - 1:
                    raise LLMError(f"LLM request failed: {err}") from err
            else:
                if resp.status_code < 400:
                    return resp.json()
                retryable = resp.status_code in (408, 409, 429) or resp.status_code >= 500
                if not retryable or attempt == attempts - 1:
                    raise LLMError(f"LLM API error {resp.status_code}: {resp.text[:300]}")
                retry_after = resp.headers.get("retry-after", "")
                if retry_after.replace(".", "", 1).isdigit():
                    wait = min(60.0, float(retry_after)) + random.random()
            time.sleep(wait)
        raise LLMError("LLM request failed")

    def _openai_stream(self, messages, model, max_tokens):
        url = self.s.llm_base_url.rstrip("/") + "/chat/completions"
        body = {
            "model": model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        with self._http.stream("POST", url, headers=self._headers(), json=body) as resp:
            if resp.status_code >= 400:
                resp.read()
                raise LLMError(f"LLM API error {resp.status_code}: {resp.text[:300]}")
            for line in resp.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    event = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                usage = event.get("usage")
                piece = ""
                choices = event.get("choices") or []
                if choices:
                    piece = (choices[0].get("delta") or {}).get("content") or ""
                if usage:
                    yield piece, usage.get("prompt_tokens"), usage.get("completion_tokens")
                elif piece:
                    yield piece, None, None

    # ---------- accounting ----------

    def _usage(self, model: str, tokens_in: int, tokens_out: int, started: float) -> Usage:
        cost = tokens_in / 1e6 * self.s.price_input_per_1m + tokens_out / 1e6 * self.s.price_output_per_1m
        return Usage(model, tokens_in, tokens_out, round(cost, 6), _ms(started))

    def _record(self, purpose: str, usage: Usage, repo_id: int | None, ok: bool = True) -> None:
        with session_scope() as db:
            db.add(
                LlmCall(
                    repo_id=repo_id,
                    purpose=purpose,
                    model=usage.model,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cost_usd=usage.cost_usd,
                    latency_ms=usage.latency_ms,
                    ok=ok,
                )
            )

    def _check_spend_cap(self) -> None:
        if self.s.daily_spend_cap_usd <= 0:
            return
        spent = spend_today()
        if spent >= self.s.daily_spend_cap_usd:
            raise SpendCapExceeded(
                f"Daily LLM spend cap reached (${spent:.2f} of ${self.s.daily_spend_cap_usd:.2f}). Try again tomorrow."
            )


def spend_today() -> float:
    midnight = datetime.combine(datetime.now(UTC).date(), dtime.min, tzinfo=UTC)
    with session_scope() as db:
        value = db.scalar(select(func.coalesce(func.sum(LlmCall.cost_usd), 0.0)).where(LlmCall.created_at >= midnight))
    return float(value or 0.0)


def _prompt_tokens(messages: list[dict]) -> int:
    return sum(estimate_tokens(m.get("content") or "") for m in messages)


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None or _client.s is not get_settings():
        _client = LLMClient()
    return _client
