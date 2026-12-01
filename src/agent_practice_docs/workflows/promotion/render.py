"""Render the governed document that a promotion publishes."""

from __future__ import annotations

import posixpath
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from agent_practice_docs.workflows.promotion.models import PromotionRequest
from agent_practice_docs.workflows.promotion.values import hash_text
from agent_practice_docs.workflows.documents.scaffold_doc import render as render_scaffold

if TYPE_CHECKING:
    pass


_CANONICAL_RELATES_PLACEHOLDER = "- **Relates to:** [<governed doc>](<relative/path.md>)"


def render_promotion_output(
    repo: Path,
    request: PromotionRequest,
    source_text: str,
    *,
    rendered_date: str | None = None,
) -> tuple[Path, str]:
    """Render the canonical governed template plus unverified promotion provenance."""
    rendered_path, scaffold = render_scaffold(
        request.kind,
        request.slug,
        date.today().isoformat() if rendered_date is None else rendered_date,
        request.status,
        repo=repo,
    )
    return rendered_path, _render_document(request, rendered_path, scaffold, source_text)


def _render_document(
    request: PromotionRequest, rendered_path: Path, scaffold: str, source_text: str
) -> str:
    if all(claim.evidence_paths for claim in request.claims):
        claim_lines = "\n".join(f"- **{claim.claim_id}:** {claim.text}" for claim in request.claims)
        evidence_section = "\n".join(
            f"- `{path}`" for claim in request.claims for path in claim.evidence_paths
        )
        provenance_statement = (
            "Its source is unverified recall; treat only the cited repository evidence as support "
            "for the claims below."
        )
    else:
        claim_lines = "\n".join(
            f"- **{claim.claim_id}:** {claim.text}"
            + (
                " _(unverified: no repository evidence was supplied)_"
                if not claim.evidence_paths
                else ""
            )
            for claim in request.claims
        )
        evidence_section = "\n".join(
            (
                "\n".join(f"- `{path}`" for path in claim.evidence_paths)
                if claim.evidence_paths
                else (
                    f"- **{claim.claim_id}:** No repository evidence was supplied; "
                    "this claim remains unverified."
                )
            )
            for claim in request.claims
        )
        if any(claim.evidence_paths for claim in request.claims):
            provenance_statement = (
                "Its source is unverified recall; treat only the cited repository evidence as "
                "support for the claims below. Claims marked unverified have no cited repository "
                "evidence."
            )
        else:
            provenance_statement = (
                "No repository evidence was supplied, so every promotion claim remains unverified."
            )
    completed_scaffold = (
        scaffold.replace("Owner: <Owner>", "Owner: memory promotion")
        .replace(
            "<when a future agent should pull this up>", "reviewing evidence-bound memory promotion"
        )
        .replace(
            "<comma-separated keywords, error strings, component names>",
            "private memory, promotion, unverified",
        )
        .replace(
            "<comma-separated keywords, component names, feature names>",
            "private memory, promotion, unverified",
        )
    )
    anchor_relative_path = posixpath.relpath(
        request.anchor_path, start=rendered_path.parent.as_posix()
    )
    completed_scaffold = completed_scaffold.replace(
        _CANONICAL_RELATES_PLACEHOLDER,
        f"- **Relates to:** [{request.anchor_path}]({anchor_relative_path})",
    )
    provenance = (
        "\n## Promotion provenance\n\n"
        f"This document was generated from scoped private memory. {provenance_statement}\n\n"
        "## Promotion claims\n\n"
        f"{claim_lines}\n\n"
        "## Promotion evidence\n\n"
        f"{evidence_section}\n\n"
        "## Source fingerprint\n\n"
        f"`{hash_text(source_text)}`\n"
    )
    return completed_scaffold.rstrip() + provenance
