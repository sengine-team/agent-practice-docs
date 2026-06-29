from __future__ import annotations

import dataclasses
import re
import shutil
from datetime import datetime
from pathlib import Path

from docgraph.slug import github_slug


class HandoffError(Exception): ...


def handoff_filename(slug: str, now: datetime) -> str:
    return f"{now.strftime('%Y-%m-%d-%H%M%S')}-{github_slug(slug)}.md"


def read_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---\n"):
        raise HandoffError("missing frontmatter block")
    end = text.find("\n---", 4)
    if end == -1:
        raise HandoffError("unterminated frontmatter block")
    out: dict[str, str] = {}
    for line in text[4:end].splitlines():
        if not line.strip():
            continue
        if ":" not in line:
            raise HandoffError(f"malformed frontmatter line: {line!r}")
        key, _, val = line.partition(":")
        out[key.strip()] = val.strip().strip('"')
    return out


@dataclasses.dataclass
class SelectResult:
    selected: Path | None
    others: list[Path]
    malformed: list[Path]


def select_active(handoff_dir: Path) -> SelectResult:
    active: list[Path] = []
    malformed: list[Path] = []
    for p in sorted(handoff_dir.glob("*.md")):  # filename = sort key
        try:
            fm = read_frontmatter(p.read_text())
        except HandoffError:
            malformed.append(p)
            continue
        if fm.get("status") == "active":
            active.append(p)
    if not active:
        return SelectResult(None, [], malformed)
    return SelectResult(active[-1], active[:-1], malformed)  # newest last


_BACKTICK = re.compile(r"`([^`]+)`")
# a path-ish span: no spaces, and either contains a "/" or ends in a known
# doc/code extension (so version strings like `v1.0.0` are NOT treated as paths)
_NOSPACE = re.compile(r"^[\w./-]+$")
_EXT = re.compile(r"\.(md|py|toml|ya?ml|json|txt|sh|js|ts|tsx|rs|go|cfg|ini)$")


def _is_pointer(span: str) -> bool:
    return bool(_NOSPACE.match(span)) and ("/" in span or bool(_EXT.search(span)))


def extract_pointers(text: str) -> list[str]:
    out: list[str] = []
    in_section = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_section = line.strip().lower() == "## pointers"
            continue
        if in_section:
            out.extend(m for m in _BACKTICK.findall(line) if _is_pointer(m))
    return out


def missing_pointers(pointers: list[str], root: Path) -> list[str]:
    return [p for p in pointers if not (root / p).exists()]


_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("bearer-token", re.compile(r"(?i)authorization:\s*bearer\s+\S+")),
    ("anthropic-key", re.compile(r"sk-ant-[A-Za-z0-9-]{8,}")),
    ("openai-key", re.compile(r"sk-[A-Za-z0-9]{20,}")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("generic-secret", re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9/+_-]{16,}")),
]


@dataclasses.dataclass
class SecretHit:
    line_no: int
    label: str
    snippet: str


def scan_secrets(text: str) -> list[SecretHit]:
    hits: list[SecretHit] = []
    for i, line in enumerate(text.splitlines(), start=1):
        for label, pat in _SECRET_PATTERNS:
            if pat.search(line):
                hits.append(SecretHit(i, label, line.strip()[:80]))
    return hits


def retire_handoff(predecessor: Path, successor_name: str, archive_dir: Path, now: datetime) -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    dest = archive_dir / predecessor.name
    if not predecessor.exists():
        return dest  # idempotent: already archived (or nothing to do)
    body = predecessor.read_text()
    fm = read_frontmatter(body)  # preserve the predecessor's own owner/level/created (portability, m5)
    end = body.find("\n---", 4)
    after = body[end + 4 :] if body.startswith("---\n") and end != -1 else "\n" + body
    today = now.strftime("%Y-%m-%d")
    level, owner = fm.get("level", ""), fm.get("owner", "")
    header = (
        "---\nkind: archive\nstatus: retired\n"
        + (f'level: "{level}"\n' if level else "")
        + (f'owner: "{owner}"\n' if owner else "")
        + f'created: "{fm.get("created", today)}"\nlast_verified: "{today}"\n---\n\n'
        f"> **Retired — superseded by `docs/handoff/{successor_name}`.**\n"
    )
    dest.write_text(header + after)
    predecessor.unlink()
    return dest


def prune_archive(archive_dir: Path, keep: int) -> list[Path]:
    if not archive_dir.exists():
        return []
    files = sorted(archive_dir.glob("*.md"))  # oldest first
    to_delete = files[:-keep] if keep > 0 else files
    for p in to_delete:
        p.unlink()
    return to_delete
