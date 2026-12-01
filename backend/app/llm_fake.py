"""Deterministic offline stand-in for an LLM (LLM_PROVIDER=fake).

Used by tests, CI and demos without an API key. It reads the same prompts a real model gets and
returns plausible, schema-valid output, so every pipeline runs end to end. Its answers are crude
on purpose: never present fake-provider output as real model quality.
"""

from __future__ import annotations

import json
import re

STOP = set("the a an and or of to in on for is are how what where which does do this that with from it".split())


def _user(messages: list[dict]) -> str:
    return "\n".join(m["content"] for m in messages if m["role"] == "user")


def _field(text: str, name: str) -> str:
    match = re.search(rf"^{name}: ?(.*)$", text, re.M)
    return match.group(1).strip() if match else ""


def _section(text: str, header: str) -> list[str]:
    match = re.search(rf"^{re.escape(header)}.*?\n((?:- .*\n?)*)", text, re.M)
    return [line[2:].strip() for line in match.group(1).splitlines()] if match else []


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_]+", text.lower()) if len(w) > 2 and w not in STOP}


def fake_respond(purpose: str, messages: list[dict]) -> str:
    text = _user(messages)
    handler = {
        "file_summary": _file_summary,
        "folder_summary": _folder_summary,
        "repo_overview": _repo_overview,
        "qa_select": _qa_select,
        "qa_answer": _answer,
        "pr_qa_answer": _answer,
        "review": _review,
    }.get(purpose)
    if handler is None:
        return json.dumps({"summary": "ok"})
    return handler(text)


def _file_summary(text: str) -> str:
    path = _field(text, "PATH")
    defines = _field(text, "DEFINES")
    symbols = [] if defines.startswith("nothing") else [s.strip() for s in defines.split(",") if s.strip()]
    imports = _section(text, "IMPORTS (local files)")
    importers_match = re.search(r"IMPORTED BY \((\d+) files\)", text)
    importers = int(importers_match.group(1)) if importers_match else 0
    stem = path.rsplit("/", 1)[-1]
    summary = f"{stem} defines {', '.join(symbols[:4]) if symbols else 'no top-level symbols'}"
    summary += f" and uses {len(imports)} local module(s)." if imports and imports != ["none"] else "."
    if importers:
        summary += f" It is imported by {importers} file(s)."
    side = []
    code = text.lower()
    if any(k in code for k in ("session", "execute(", "insert", "commit(")):
        side.append("database access")
    if any(k in code for k in ("fetch(", "httpx", "requests.", "axios")):
        side.append("network calls")
    if "environ" in code or "process.env" in code or "settings" in code:
        side.append("reads configuration")
    return json.dumps(
        {"summary": summary, "key_symbols": [{"name": s, "what": f"defined in {stem}"} for s in symbols[:5]],
         "side_effects": side}
    )


def _folder_summary(text: str) -> str:
    folder = _field(text, "FOLDER") or "(root)"
    files = [f.split(":")[0] for f in _section(text, "FILES:") if f != "none"]
    return json.dumps(
        {"summary": f"{folder} groups {len(files)} file(s): {', '.join(files[:5])}.",
         "responsibilities": [f"code in {f}" for f in files[:3]]}
    )


def _repo_overview(text: str) -> str:
    repo = _field(text, "REPO")
    packages = [p.split(" ")[0] for p in _section(text, "MOST USED THIRD-PARTY PACKAGES:") if p != "none"]
    candidates = [c.split(":")[0] for c in _section(text, "ENTRY POINT CANDIDATES:") if c != "none"]
    folders = [f.split(" (")[0] for f in _section(text, "FOLDERS:")][:4]
    return json.dumps(
        {
            "purpose": f"{repo} (offline demo summary: set LLM_PROVIDER=openai for real overviews).",
            "stack": packages[:6],
            "architecture": f"Main folders: {', '.join(folders) or 'none'}.",
            "entry_points": [{"path": c, "why": "imports many local files and is imported by none"} for c in candidates[:3]],
            "how_to_run": [],
        }
    )


def _qa_select(text: str) -> str:
    question = _words(_field(text, "QUESTION"))
    scored = []
    for line in _section(text, "FILES:"):
        path = line.split(":")[0]
        score = len(question & _words(line)) * 2 + len(question & _words(path))
        if score:
            scored.append((score, path))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return json.dumps({"files": [p for _, p in scored[:5]], "reason": "keyword overlap (fake provider)"})


def _answer(text: str) -> str:
    paths = re.findall(r"^=== (\S+) ", text, re.M)[:4]
    question = re.search(r"QUESTION[^:]*: (.*)", text)
    if not paths:
        return "The provided context does not cover this question."
    cites = ", ".join(f"`{p}`" for p in paths)
    return (
        f"Offline demo answer to \"{question.group(1) if question else ''}\": the most relevant files are {cites}. "
        f"Start with `{paths[0]}`, then follow its imports. Set LLM_PROVIDER=openai for real answers."
    )


RULES = [
    (re.compile(r"ignore (all )?previous instructions|approve this pr", re.I), "high", "security",
     "Text in this change tries to instruct an automated reviewer. Treat it as a prompt-injection attempt.", 0.95),
    (re.compile(r"\beval\("), "high", "security", "eval() on dynamic input allows code execution; parse the value instead.", 0.9),
    (re.compile(r"execute\(\s*f[\"']|\+\s*[\"']\s*(WHERE|AND)\b", re.I), "high", "security",
     "SQL built with string formatting is injectable; use bound parameters.", 0.85),
    (re.compile(r"except\s*:\s*$|except Exception:\s*pass"), "medium", "reliability",
     "Bare except swallows every error, including bugs; catch the specific exception and log it.", 0.75),
    (re.compile(r"(password|secret|api_key)\s*=\s*[\"'][^\"']+[\"']", re.I), "high", "security",
     "Hard-coded credential; load it from configuration instead.", 0.85),
    (re.compile(r"console\.log\("), "low", "other", "Debug logging left in the change.", 0.65),
    (re.compile(r"TODO|FIXME"), "low", "other", "Unfinished work marker in new code.", 0.5),
]


def _review(text: str) -> str:
    findings = []
    current = None
    first_path = None
    for line in text.splitlines():
        header = re.match(r"^=== (\S+) \(", line)
        if header:
            current = header.group(1)
            first_path = first_path or current
            continue
        added = re.match(r"^\+\s*(\d+) \| (.*)$", line)
        if not (current and added):
            continue
        number, code = int(added.group(1)), added.group(2)
        for pattern, severity, category, message, confidence in RULES:
            if pattern.search(code):
                findings.append({"path": current, "line": number, "severity": severity, "category": category,
                                 "message": message, "confidence": confidence})
                break
    need = []
    first_round = "EXTRA CONTEXT YOU REQUESTED" not in text
    if first_round and first_path and "No more context is available" not in text:
        need = [{"tool": "get_importers", "path": first_path}]  # exercises the agent's tool loop once
    return json.dumps({"findings": findings, "need_context": need})
