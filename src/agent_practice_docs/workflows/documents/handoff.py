from __future__ import annotations

import dataclasses
import re
from pathlib import Path
from typing import TYPE_CHECKING

from markdown_it import MarkdownIt

from agent_practice_docs.core.config import resolve_workspace
from agent_practice_docs.core.slug import github_slug

if TYPE_CHECKING:
    from datetime import datetime


class HandoffError(Exception): ...


def resolve_handoff_path(raw: str, *, sidecar: Path | None = None) -> tuple[Path, Path | None]:
    p = Path(raw)
    if p.is_absolute():
        return p, None
    ws = resolve_workspace(Path(), sidecar=sidecar, require_git=False)
    return (ws.docs_root / p, ws.docs_root) if ws.is_sidecar else (p, None)


def display_handoff_path(path: Path, base: Path | None) -> str:
    return path.relative_to(base).as_posix() if base is not None else path.as_posix()


def missing_workspace_pointers(
    file: str, root: str = ".", *, sidecar: Path | None = None
) -> list[str]:
    fpath, _ = resolve_handoff_path(file, sidecar=sidecar)
    pointers = extract_pointers(fpath.read_text(encoding="utf-8"))
    ws = resolve_workspace(Path(), sidecar=sidecar, require_git=False)
    if ws.is_sidecar and root == ".":
        return [
            m for m in missing_pointers(pointers, ws.docs_root) if not (ws.app_root / m).exists()
        ]
    return missing_pointers(pointers, Path(root))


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


@dataclasses.dataclass
class HandoffRecord:
    path: Path
    scope: str
    worktree: str
    branch: str


def _matches_scope(fm: dict[str, str], scope: str | None, worktree: str | None) -> bool:
    if scope is not None and fm.get("scope", "") != scope:
        return False
    return not (worktree is not None and fm.get("worktree", "") != worktree)


def select_active(
    handoff_dir: Path, *, scope: str | None = None, worktree: str | None = None
) -> SelectResult:
    active: list[Path] = []
    malformed: list[Path] = []
    for p in sorted(handoff_dir.glob("*.md")):  # filename = sort key
        try:
            fm = read_frontmatter(p.read_text())
        except HandoffError:
            malformed.append(p)
            continue
        if fm.get("status") == "active" and _matches_scope(fm, scope, worktree):
            active.append(p)
    if not active:
        return SelectResult(None, [], malformed)
    return SelectResult(active[-1], active[:-1], malformed)  # newest last


def list_active(
    handoff_dir: Path, *, scope: str | None = None, worktree: str | None = None
) -> list[HandoffRecord]:
    out: list[HandoffRecord] = []
    for p in sorted(handoff_dir.glob("*.md")):
        try:
            fm = read_frontmatter(p.read_text())
        except HandoffError:
            continue
        if fm.get("status") != "active" or not _matches_scope(fm, scope, worktree):
            continue
        out.append(
            HandoffRecord(
                path=p,
                scope=fm.get("scope", ""),
                worktree=fm.get("worktree", ""),
                branch=fm.get("branch", ""),
            )
        )
    return out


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
            # I1: prefix match so "## Pointers (key files)" still works
            in_section = line.strip().lower().startswith("## pointers")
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
    # m1: allow - and _ in key body so sk-proj-... is caught; no backtracking risk
    ("openai-key", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    (
        "generic-secret",
        re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[A-Za-z0-9/+_-]{16,}"),
    ),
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
            m = pat.search(line)
            if m:
                # m3: mask the matched secret span with *** so snippets never
                # carry the raw secret value
                masked = line[: m.start()] + "***" + line[m.end() :]
                hits.append(SecretHit(i, label, masked.strip()[:80]))
    return hits


def retire_handoff(
    predecessor: Path, successor_name: str, archive_dir: Path, now: datetime
) -> Path:
    archive_dir.mkdir(parents=True, exist_ok=True)
    dest = archive_dir / predecessor.name
    try:
        body = predecessor.read_text()
    except FileNotFoundError:
        return dest  # idempotent: already archived (or nothing to do)
    # m5: catch HandoffError from read_frontmatter and re-raise naming the file
    try:
        fm = read_frontmatter(body)
    except HandoffError as exc:
        raise HandoffError(f"{predecessor}: {exc}") from exc
    end = body.find("\n---", 4)
    after = body[end + 4 :] if body.startswith("---\n") and end != -1 else "\n" + body
    today = now.strftime("%Y-%m-%d")
    # Preserve every original field, not a fixed allowlist: `kind`/`status` are
    # forced to the archive values and `created`/`last_verified` are recomputed
    # below, but everything else (scope, worktree, branch, handoff_reason, host,
    # base_commit, supersedes, ...) must survive retirement unchanged, since this
    # header is the permanent record of a retired handoff.
    recomputed = {"kind", "status", "created", "last_verified"}
    preserved = "".join(
        f'{key}: "{val}"\n' for key, val in fm.items() if key not in recomputed and val
    )
    banner = f"> **Retired — superseded by `docs/handoff/{successor_name}`.**"
    header = (
        "---\nkind: archive\nstatus: retired\n"
        + preserved
        + f'created: "{fm.get("created", today)}"\nlast_verified: "{today}"\n---\n\n'
    )
    dest.write_text(header + _insert_retirement_banner(after, banner))
    predecessor.unlink(missing_ok=True)
    return dest


def _insert_retirement_banner(body: str, banner: str) -> str:
    """Put a retirement notice below the original H1 with lint-safe spacing."""
    content = _normalize_top_level_h1_indentation(body.lstrip("\n"))
    heading_end = _top_level_h1_end_offset(content)
    if heading_end is None:
        return f"{banner}\n\n{content}" if content else f"{banner}\n"
    before = content[:heading_end].rstrip("\n")
    after_heading = content[heading_end:].lstrip("\n")
    suffix = f"\n\n{after_heading}" if after_heading else "\n"
    return f"{before}\n\n{banner}{suffix}"


def _top_level_h1_end_offset(text: str) -> int | None:
    """Return the character offset after the first real, top-level Markdown H1."""
    lines = text.splitlines(keepends=True)
    for token in MarkdownIt().parse(text):
        if token.type != "heading_open" or token.tag != "h1" or token.level != 0:
            continue
        if token.map is not None:
            return sum(len(line) for line in lines[: token.map[1]])
    return None


def _normalize_top_level_h1_indentation(text: str) -> str:
    """Remove Markdownlint-invalid indentation from a real top-level H1."""
    lines = text.splitlines(keepends=True)
    for token in MarkdownIt().parse(text):
        if (
            token.type == "heading_open"
            and token.tag == "h1"
            and token.level == 0
            and token.map is not None
        ):
            for line_index in range(token.map[0], token.map[1]):
                lines[line_index] = re.sub(r"^ {1,3}", "", lines[line_index])
            return "".join(lines)
    return text


def prune_archive(archive_dir: Path, keep: int) -> list[Path]:
    if not archive_dir.exists():
        return []
    files = sorted(archive_dir.glob("*.md"))  # oldest first
    # m2: negative (or zero) keep means keep-all — delete nothing
    if keep <= 0:
        to_delete: list[Path] = []
    else:
        to_delete = files[:-keep] if len(files) > keep else []
    for p in to_delete:
        p.unlink()
    return to_delete
