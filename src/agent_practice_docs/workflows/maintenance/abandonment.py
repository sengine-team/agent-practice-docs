from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from agent_practice_docs.core.config import AbandonmentConfig

_EPSILON = 1e-9


@dataclass(frozen=True)
class AbandonmentMetric:
    candidate: bool
    subject_churn: int
    x_days: int
    age_days: int
    velocity: float


def compute_abandonment(
    *,
    doc_anchor: date,
    age_days: int,
    subject_churn: int,
    subject_velocity: float,
    cfg: AbandonmentConfig,
    freshness_days: int,
) -> AbandonmentMetric:
    effective_min = max(cfg.min_age_days, freshness_days)
    raw_x = cfg.commit_budget / max(subject_velocity, _EPSILON)
    x_days = int(min(max(raw_x, effective_min), cfg.max_age_days))
    candidate = subject_churn > cfg.commit_floor and age_days > x_days
    return AbandonmentMetric(
        candidate=candidate,
        subject_churn=subject_churn,
        x_days=x_days,
        age_days=age_days,
        velocity=subject_velocity,
    )


def subject_pathspec(roots: list[str]) -> list[str]:
    # "everything except the docs roots" — what the docs describe.
    docs_roots = [r.strip("/").split("/")[0] for r in roots if r not in (".", "")]
    excludes = [f":(exclude){d}" for d in dict.fromkeys(docs_roots)]
    return [".", *excludes]


def is_shallow(repo_root: Path) -> bool:
    out = _git(repo_root, ["rev-parse", "--is-shallow-repository"])
    return out.strip() == "true"


def repo_age_days(repo_root: Path, today: date) -> int | None:
    first = _git(repo_root, ["log", "--max-parents=0", "--format=%cs"]).strip().splitlines()
    if not first:
        return None
    try:
        return (today - date.fromisoformat(first[-1])).days
    except ValueError:
        return None


def subject_commits_since(repo_root: Path, since: date, pathspec: list[str]) -> int:
    out = _git(
        repo_root,
        [
            "rev-list",
            "--count",
            "--no-merges",
            f"--since={since.isoformat()}",
            "HEAD",
            "--",
            *pathspec,
        ],
    )
    try:
        return int(out.strip() or "0")
    except ValueError:
        return 0


def _git(repo_root: Path, args: list[str]) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout if result.returncode == 0 else ""
