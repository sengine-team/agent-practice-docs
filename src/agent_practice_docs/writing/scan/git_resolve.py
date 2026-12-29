"""Resolve commit IDs against a local Git object database and build their web links."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from pathlib import Path


_REPOSITORY_ENV = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_NAMESPACE",
    "GIT_QUARANTINE_PATH",
}
_PLACEHOLDER = re.compile(r"\{([a-z]+)\}")
_OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_GIT_ENV = {
    "GIT_ALLOW_PROTOCOL": "",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
}


@dataclass(frozen=True)
class Commit:
    input: str
    status: Literal["resolved", "ambiguous", "missing", "wrong-type"]
    oid: str | None = None
    subject: str | None = None


@dataclass(frozen=True)
class GitLinks:
    commit: str | None = None
    compare: str | None = None

    def __post_init__(self) -> None:
        for template, fields in (
            (self.commit, ("commit",)),
            (self.compare, ("base", "operator", "head")),
        ):
            if template is None:
                continue
            detected = _PLACEHOLDER.findall(template)
            remainder = _PLACEHOLDER.sub("", template)
            if sorted(detected) != sorted(fields) or "{" in remainder or "}" in remainder:
                raise ValueError(
                    f"Expected exactly these Git link placeholders: {', '.join(fields)}."
                )
            if any(ord(char) <= 32 or ord(char) >= 127 or char in '<>()\\"' for char in template):
                raise ValueError("Git link templates must contain printable URL characters.")
            parsed = urlsplit(template)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or _PLACEHOLDER.search(parsed.netloc) is not None
            ):
                raise ValueError("Git link templates need a fixed HTTPS host and no credentials.")


class GitResolver:
    def __init__(self, repo: Path) -> None:
        self.repo: Path = repo.resolve(strict=True)
        self.environment: dict[str, str] = {
            **{key: value for key, value in os.environ.items() if key not in _REPOSITORY_ENV},
            **_GIT_ENV,
        }
        self.cache: dict[str, Commit] = {}
        self._git("rev-parse", "--absolute-git-dir")

    def _git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "--no-replace-objects", "-C", str(self.repo), *args],
            env=self.environment,
            check=True,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        ).stdout.strip()

    def resolve(self, value: str) -> Commit:
        short = value.lower()
        if short in self.cache:
            cached = self.cache[short]
            return Commit(value, cached.status, cached.oid, cached.subject)
        matches = tuple(
            dict.fromkeys(self._git("rev-parse", f"--disambiguate={short}").splitlines())
        )
        if any(_OID.fullmatch(oid) is None or not oid.startswith(short) for oid in matches):
            raise ValueError("Git returned an unexpected object ID.")
        if not matches:
            result = Commit(value, "missing")
        elif len(matches) == 1:
            (oid,) = matches
            if self._git("cat-file", "-t", oid) != "commit":
                result = Commit(value, "wrong-type", oid)
            else:
                subject = self._git(
                    "show",
                    "-s",
                    "--no-show-signature",
                    "--no-notes",
                    "--no-ext-diff",
                    "--format=%s",
                    "--encoding=UTF-8",
                    oid,
                    "--",
                )
                result = Commit(value, "resolved", oid, subject)
        else:
            result = Commit(value, "ambiguous")
        self.cache[short] = result
        return result


def target_url(commits: tuple[Commit, ...], operator: str | None, links: GitLinks) -> str | None:
    if not commits:
        return None
    first, *remaining = commits
    if first.status != "resolved" or first.oid is None:
        return None
    if operator is None:
        return links.commit.replace("{commit}", first.oid) if links.commit else None
    if not remaining:
        return None
    second = remaining[0]
    if second.status != "resolved" or second.oid is None or links.compare is None:
        return None
    return (
        links.compare.replace("{base}", first.oid)
        .replace("{operator}", operator)
        .replace("{head}", second.oid)
    )
