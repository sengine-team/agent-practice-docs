"""Build token-exact query and document pairs for the original reranker."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from scripts.benchmarks.rerank.original_errors import OriginalRerankError

if TYPE_CHECKING:
    from collections.abc import Sequence


@runtime_checkable
class TokenEncoding(Protocol):
    """The narrow tokenizers.Encoding surface used without decoding windows."""

    @property
    def ids(self) -> Sequence[int]: ...

    @property
    def attention_mask(self) -> Sequence[int]: ...

    @property
    def overflowing(self) -> Sequence[object]: ...

    def truncate(self, max_length: int, stride: int, direction: str) -> None: ...


@runtime_checkable
class TokenizerBackend(Protocol):
    """The fast-tokenizer backend operations that preserve original token IDs."""

    def encode(self, sequence: str, add_special_tokens: bool) -> object: ...

    def post_process(
        self, first: TokenEncoding, second: TokenEncoding, add_special_tokens: bool
    ) -> object: ...


@dataclass(frozen=True)
class PairBudget:
    """The explicit special-token and content-token budget for one query."""

    maximum_pair_tokens: int
    query_tokens: int
    special_tokens: int
    document_window_tokens: int


def encoding(value: object, *, context: str, allow_empty: bool = False) -> TokenEncoding:
    if not isinstance(value, TokenEncoding):
        raise OriginalRerankError(f"{context} did not return a tokenizers Encoding")
    ids = value.ids
    mask = value.attention_mask
    if (
        len(ids) != len(mask)
        or (not allow_empty and not ids)
        or any(type(item) is not int or item < 0 for item in ids)
    ):
        raise OriginalRerankError(f"{context} contains invalid token IDs or attention mask")
    return value


def token_ids(encoding: TokenEncoding, *, context: str) -> list[int]:
    ids = list(encoding.ids)
    if not ids or any(type(item) is not int or item < 0 for item in ids):
        raise OriginalRerankError(f"{context} contains invalid token IDs")
    return ids


def pair_budget(
    *, backend: TokenizerBackend, query: str, maximum_pair_tokens: int
) -> tuple[TokenEncoding, PairBudget]:
    """Encode a query once and calculate the available document window size."""
    if not query:
        raise OriginalRerankError("rerank query must be non-empty")
    if maximum_pair_tokens < 1:
        raise OriginalRerankError("maximum pair tokens must be positive")
    query_encoding = encoding(
        backend.encode(query, add_special_tokens=False), context="query tokenizer"
    )
    empty_document = encoding(
        backend.encode("", add_special_tokens=False),
        context="empty document tokenizer",
        allow_empty=True,
    )
    special_pair = encoding(
        backend.post_process(query_encoding, empty_document, add_special_tokens=True),
        context="tokenizer pair postprocessor",
    )
    query_tokens = len(token_ids(query_encoding, context="query tokenizer"))
    special_tokens = (
        len(token_ids(special_pair, context="tokenizer pair postprocessor")) - query_tokens
    )
    document_window_tokens = maximum_pair_tokens - query_tokens - special_tokens
    if special_tokens < 1 or document_window_tokens < 1:
        raise OriginalRerankError(
            "query plus pair special tokens leaves no document token budget; "
            "shorten the query or raise --max-pair-tokens within model limits"
        )
    return query_encoding, PairBudget(
        maximum_pair_tokens=maximum_pair_tokens,
        query_tokens=query_tokens,
        special_tokens=special_tokens,
        document_window_tokens=document_window_tokens,
    )


def document_windows(
    *, backend: TokenizerBackend, document: str, budget: PairBudget, overlap: int
) -> list[TokenEncoding]:
    """Return complete, ordered token windows without decode/re-encode drift."""
    if not document:
        raise OriginalRerankError("rerank documents must be non-empty")
    if overlap < 0 or overlap >= budget.document_window_tokens:
        raise OriginalRerankError("window overlap must be non-negative and smaller than the window")
    encoded = encoding(
        backend.encode(document, add_special_tokens=False), context="document tokenizer"
    )
    original_ids = token_ids(encoded, context="document tokenizer")
    encoded.truncate(budget.document_window_tokens, stride=overlap, direction="right")
    candidates: list[TokenEncoding] = [encoded]
    for ordinal, value in enumerate(encoded.overflowing, start=1):
        candidates.append(encoding(value, context=f"document overflow window {ordinal}"))
    stride = budget.document_window_tokens - overlap
    expected: list[list[int]] = []
    start = 0
    while start < len(original_ids):
        expected.append(original_ids[start : start + budget.document_window_tokens])
        start += stride
    observed = [token_ids(window, context="document window") for window in candidates]
    if observed != expected:
        raise OriginalRerankError(
            "tokenizer truncation did not preserve complete ordered document coverage"
        )
    return candidates
