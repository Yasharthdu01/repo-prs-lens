"""GitHub access: App installation tokens (preferred), a personal token, or anonymous for public repos."""

from __future__ import annotations

import hashlib
import hmac
import threading
import time

import httpx
import jwt

from app.config import get_settings

_token_cache: dict[int, tuple[str, float]] = {}
_lock = threading.Lock()


class GitHubError(RuntimeError):
    pass


def verify_signature(secret: str, body: bytes, signature_header: str | None) -> bool:
    """Check X-Hub-Signature-256 with a constant-time comparison."""
    if not secret or not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)


def _app_jwt() -> str:
    s = get_settings()
    now = int(time.time())
    payload = {"iat": now - 60, "exp": now + 540, "iss": s.github_app_id}
    return jwt.encode(payload, s.private_key_pem, algorithm="RS256")


def app_configured() -> bool:
    s = get_settings()
    return bool(s.github_app_id and s.github_app_private_key)


def _api(method: str, path: str, token: str | None, *, app_auth: bool = False, **kwargs) -> httpx.Response:
    s = get_settings()
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if app_auth:
        headers["Authorization"] = f"Bearer {_app_jwt()}"
    elif token:
        headers["Authorization"] = f"Bearer {token}"
    with httpx.Client(base_url=s.github_api_url, timeout=30) as client:
        return client.request(method, path, headers=headers, **kwargs)


def installation_token(owner: str, name: str, installation_id: int | None = None) -> str | None:
    if not app_configured():
        return None
    if installation_id is None:
        resp = _api("GET", f"/repos/{owner}/{name}/installation", None, app_auth=True)
        if resp.status_code != 200:
            return None
        installation_id = resp.json()["id"]
    with _lock:
        cached = _token_cache.get(installation_id)
        if cached and cached[1] - time.time() > 120:
            return cached[0]
    resp = _api("POST", f"/app/installations/{installation_id}/access_tokens", None, app_auth=True)
    if resp.status_code != 201:
        raise GitHubError(f"Could not get an installation token: {resp.status_code} {resp.text[:200]}")
    token = resp.json()["token"]
    with _lock:
        _token_cache[installation_id] = (token, time.time() + 3600)
    return token


def token_for(owner: str, name: str, installation_id: int | None = None) -> str | None:
    """Best available credential for this repo, or None (anonymous, public repos only)."""
    if owner == "local":
        return None
    try:
        token = installation_token(owner, name, installation_id)
    except (GitHubError, httpx.HTTPError):
        token = None
    return token or get_settings().github_token or None


def get_pull(owner: str, name: str, number: int, token: str | None) -> dict | None:
    """PR metadata. Returns None when the API is unreachable (we can still review via git)."""
    try:
        resp = _api("GET", f"/repos/{owner}/{name}/pulls/{number}", token)
    except httpx.HTTPError:
        return None
    if resp.status_code != 200:
        return None
    data = resp.json()
    return {
        "title": data.get("title") or "",
        "author": (data.get("user") or {}).get("login") or "",
        "base_ref": (data.get("base") or {}).get("ref"),
        "head_sha": (data.get("head") or {}).get("sha"),
        "body": data.get("body") or "",
    }


def post_review(owner: str, name: str, number: int, commit_sha: str, body: str, comments: list[dict],
                token: str) -> int:
    payload = {"commit_id": commit_sha, "body": body, "event": "COMMENT", "comments": comments}
    resp = _api("POST", f"/repos/{owner}/{name}/pulls/{number}/reviews", token, json=payload)
    if resp.status_code == 422 and comments:
        # A comment pointed at a line GitHub won't accept: fall back to a single summary review.
        payload["comments"] = []
        resp = _api("POST", f"/repos/{owner}/{name}/pulls/{number}/reviews", token, json=payload)
    if resp.status_code not in (200, 201):
        raise GitHubError(f"Posting the review failed: {resp.status_code} {resp.text[:300]}")
    return int(resp.json()["id"])
