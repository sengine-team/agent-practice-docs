"""The error the original-checkpoint experiment raises."""

from __future__ import annotations


class OriginalRerankError(RuntimeError):
    """Raised when the original-checkpoint experiment cannot be reproduced safely."""
