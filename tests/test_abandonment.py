from __future__ import annotations

from datetime import date

from agent_practice_docs.core.config import AbandonmentConfig
from agent_practice_docs.workflows.maintenance.abandonment import (
    AbandonmentMetric,
    compute_abandonment,
    subject_pathspec,
)


def _m(
    *,
    doc_anchor: date = date(2026, 1, 1),
    age_days: int = 400,
    subject_churn: int = 100,
    subject_velocity: float = 10.0,
    cfg: AbandonmentConfig | None = None,
    freshness_days: int = 30,
) -> AbandonmentMetric:
    return compute_abandonment(
        doc_anchor=doc_anchor,
        age_days=age_days,
        subject_churn=subject_churn,
        subject_velocity=subject_velocity,
        cfg=cfg if cfg is not None else AbandonmentConfig(),
        freshness_days=freshness_days,
    )


def test_candidate_when_both_conditions_hold():
    m = _m()
    assert isinstance(m, AbandonmentMetric)
    assert m.candidate is True
    assert (
        m.x_days == 30
    )  # commit_budget/velocity=50/10=5, clamped up to max(min_age=14, freshness=30)


def test_not_candidate_when_churn_below_floor():
    assert _m(subject_churn=5).candidate is False


def test_not_candidate_when_age_below_x():
    # high velocity -> small X, but age tiny
    assert _m(age_days=5, subject_velocity=10.0).candidate is False


def test_min_age_never_below_freshness():
    # velocity huge -> commit_budget/velocity ~0 -> clamps up to max(min_age, freshness)
    m = _m(subject_velocity=1000.0, freshness_days=30, age_days=20)
    assert m.x_days >= 30
    assert m.candidate is False  # age 20 < x 30


def test_zero_velocity_clamps_to_max():
    m = _m(subject_velocity=0.0)
    assert m.x_days == AbandonmentConfig().max_age_days


def test_subject_pathspec_excludes_docs_roots():
    spec = subject_pathspec(["docs"])
    assert ":(exclude)docs" in " ".join(spec)
