from __future__ import annotations

from datetime import date

from docgraph.abandonment import AbandonmentMetric, compute_abandonment, subject_pathspec
from docgraph.config import AbandonmentConfig


def _m(**kw):
    base = dict(
        doc_anchor=date(2026, 1, 1),
        age_days=400,
        subject_churn=100,
        subject_velocity=10.0,
        cfg=AbandonmentConfig(),
        freshness_days=30,
    )
    base.update(kw)
    return compute_abandonment(**base)


def test_candidate_when_both_conditions_hold():
    m = _m()
    assert isinstance(m, AbandonmentMetric)
    assert m.candidate is True
    assert m.x_days == 30  # commit_budget/velocity=50/10=5, clamped up to max(min_age=14, freshness=30)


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
