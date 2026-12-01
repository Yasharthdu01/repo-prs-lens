"""Fetch repository code with git (works for public repos, and private ones with a token)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from app.config import get_settings

GITHUB_URL_RE = re.compile(
    r"^(?:https?://(?:www\.)?github\.com/|git@github\.com:)?(?P<owner>[A-Za-z0-9_.-]+)/(?P<name>[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)

SKIP_DIRS = {
    ".git", "node_modules", "dist", "build", "out", ".next", ".nuxt", ".svelte-kit", ".turbo", ".cache",
    "venv", ".venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox",
    "coverage", "htmlcov", "vendor", "target", "site-packages", ".idea", ".vscode", "bower_components",
}
SKIP_FILES = {
    "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "bun.lock", "bun.lockb", "poetry.lock", "uv.lock",
    "Pipfile.lock", "Cargo.lock", "composer.lock", "Gemfile.lock",
}


class SourceError(RuntimeError):
    pass


@dataclass
class RepoRef:
    owner: str
    name: str
    clone_url: str


def parse_repo_url(url: str) -> RepoRef:
    url = url.strip()
    settings = get_settings()
    if url.startswith("file://"):
        if not settings.allow_local_repos:
            raise SourceError("Local repositories are disabled on this server.")
        path = Path(url[7:])
        return RepoRef(owner="local", name=path.name, clone_url=url)
    match = GITHUB_URL_RE.match(url)
    if not match:
        raise SourceError("Enter a GitHub repo URL like https://github.com/owner/name")
    owner, name = match.group("owner"), match.group("name")
    return RepoRef(owner=owner, name=name, clone_url=f"{settings.github_git_url}/{owner}/{name}.git")


def _authed_url(clone_url: str, token: str | None) -> str:
    if token and clone_url.startswith("https://"):
        return clone_url.replace("https://", f"https://x-access-token:{token}@", 1)
    return clone_url


def _git(args: list[str], cwd: Path | None = None, token: str | None = None, timeout: int = 300) -> str:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        proc = subprocess.run(
            ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout, check=False
        )
    except subprocess.TimeoutExpired as err:
        raise SourceError(f"git {args[0]} timed out") from err
    if proc.returncode != 0:
        message = (proc.stderr or proc.stdout).strip()
        if token:
            message = message.replace(token, "***")
        raise SourceError(f"git {args[0]} failed: {message[-500:]}")
    return proc.stdout


@contextmanager
def workspace(prefix: str) -> Iterator[Path]:
    root = Path(get_settings().workdir)
    root.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=root))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def checkout(clone_url: str, dest: Path, branch: str | None = None, token: str | None = None) -> tuple[str, str]:
    """Shallow clone into dest. Returns (head_sha, branch_name)."""
    args = ["clone", "--depth", "1", "--single-branch", "--no-tags"]
    if branch:
        args += ["--branch", branch]
    _git([*args, _authed_url(clone_url, token), str(dest)], token=token)
    sha = _git(["rev-parse", "HEAD"], cwd=dest).strip()
    name = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=dest).strip()
    return sha, name


def checkout_pr(
    clone_url: str, dest: Path, number: int, base_ref: str | None, token: str | None = None
) -> tuple[str, str, str]:
    """Partial clone (no blobs until needed) with the PR head fetched from refs/pull/N/head.

    Returns (head_sha, merge_base_sha, base_ref).
    """
    _git(["clone", "--filter=blob:none", "--no-checkout", "--no-tags", _authed_url(clone_url, token), str(dest)],
         token=token)
    if not base_ref:
        base_ref = _git(["rev-parse", "--abbrev-ref", "origin/HEAD"], cwd=dest).strip().removeprefix("origin/")
    _git(["fetch", "--no-tags", "origin", f"+refs/pull/{number}/head:refs/remotes/origin/pr-{number}"], cwd=dest,
         token=token)
    head = _git(["rev-parse", f"origin/pr-{number}"], cwd=dest).strip()
    base = _git(["merge-base", f"origin/{base_ref}", head], cwd=dest).strip()
    _git(["checkout", "--quiet", head], cwd=dest, token=token)
    return head, base, base_ref


def diff(dest: Path, base: str, head: str) -> str:
    return _git(["diff", "--no-color", "--unified=3", "--no-renames", base, head], cwd=dest)


def iter_repo_files(root: Path) -> Iterator[tuple[str, Path]]:
    """Yield (repo-relative posix path, absolute path) for files worth looking at."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for filename in sorted(filenames):
            if filename in SKIP_FILES:
                continue
            absolute = Path(dirpath) / filename
            if absolute.is_symlink():
                continue
            yield absolute.relative_to(root).as_posix(), absolute


def read_text(path: Path, max_bytes: int) -> str | None:
    try:
        if path.stat().st_size > max_bytes:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:8192]:
        return None
    return data.decode("utf-8", "replace")
