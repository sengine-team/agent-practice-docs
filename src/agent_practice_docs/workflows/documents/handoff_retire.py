"""Archive a superseded handoff and prune old archives."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from markdown_it import MarkdownIt

if TYPE_CHECKING:
    from datetime import datetime
    from pathlib import Path
from agent_practice_docs.workflows.documents.handoff import HandoffError, read_frontmatter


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
