"""Unified diff parsing. Tracks new-side line numbers so findings can be posted as inline comments."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
GENERATED_SUFFIXES = (".min.js", ".min.css", ".map", ".snap", ".lock", ".svg", ".pb.go", "_pb2.py")
GENERATED_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "bun.lock"}
NON_CODE_SUFFIXES = (".md", ".rst", ".txt", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".json", ".lock", ".csv",
                     ".png", ".jpg", ".gif", ".ico", ".pdf")


@dataclass
class FileDiff:
    path: str
    status: str = "modified"  # added | modified | deleted
    binary: bool = False
    additions: int = 0
    deletions: int = 0
    added_lines: set[int] = field(default_factory=set)
    lines: list[str] = field(default_factory=list)  # raw hunk lines
    annotated: list[str] = field(default_factory=list)  # with new-side line numbers

    @property
    def patch(self) -> str:
        return "\n".join(self.lines)

    def is_reviewable(self) -> bool:
        name = posixpath.basename(self.path)
        return (
            not self.binary
            and self.status != "deleted"
            and name not in GENERATED_NAMES
            and not self.path.endswith(GENERATED_SUFFIXES)
            and not self.path.lower().endswith(NON_CODE_SUFFIXES)
            and "/dist/" not in f"/{self.path}"
            and "/vendor/" not in f"/{self.path}"
        )


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    current: FileDiff | None = None
    new_line = 0
    in_hunk = False
    for raw in text.splitlines():
        if raw.startswith("diff --git "):
            match = re.match(r"diff --git a/(.+?) b/(.+)$", raw)
            current = FileDiff(path=match.group(2) if match else raw.split(" b/")[-1])
            files.append(current)
            in_hunk = False
            continue
        if current is None:
            continue
        if not in_hunk:
            if raw.startswith("new file mode"):
                current.status = "added"
            elif raw.startswith("deleted file mode"):
                current.status = "deleted"
            elif raw.startswith("Binary files"):
                current.binary = True
            elif raw.startswith("+++ ") and raw[4:] != "/dev/null":
                current.path = raw[4:].removeprefix("b/")
        hunk = HUNK_RE.match(raw)
        if hunk:
            in_hunk = True
            new_line = int(hunk.group(1))
            current.lines.append(raw)
            current.annotated.append(raw)
            continue
        if not in_hunk:
            continue
        current.lines.append(raw)
        if raw.startswith("+"):
            current.additions += 1
            current.added_lines.add(new_line)
            current.annotated.append(f"+{new_line:>5} | {raw[1:]}")
            new_line += 1
        elif raw.startswith("-"):
            current.deletions += 1
            current.annotated.append(f"-      | {raw[1:]}")
        elif raw.startswith("\\"):
            continue
        else:
            current.annotated.append(f" {new_line:>5} | {raw[1:] if raw else ''}")
            new_line += 1
    return files
