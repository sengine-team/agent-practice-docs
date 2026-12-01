"""Read where a document's links point, for finding the headings other files link to."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:
    from html.parser import HTMLParser
    from pathlib import Path

    from markdown_it.token import Token


def markdown_hrefs(tokens: list[Token], html: HTMLParser) -> list[str]:
    """List the destination of every Markdown link in ``tokens``.

    Raw HTML blocks and inline HTML go to ``html``, which the caller reads for
    ``<a href>`` links once this returns; ``html`` is closed here.
    """
    links: list[str] = []
    for token in tokens:
        if token.type == "html_block":
            html.feed(token.content)
        for child in token.children or ():
            if child.type == "html_inline":
                html.feed(child.content)
            href = child.attrGet("href")
            if isinstance(href, str):
                links.append(href)
    html.close()
    return links


def fragment_target(href: str, source: Path, repo: Path | None) -> tuple[Path, str] | None:
    """Return the resolved file and decoded fragment a local link names, or None.

    ``source`` is the file that holds the link. A path that starts with ``/`` is
    read from ``repo`` and names nothing without one. A link with a scheme, a
    host or no fragment names no heading.
    """
    if "#" not in href:
        return None
    parts = urlsplit(href)
    if parts.scheme or parts.netloc or not parts.fragment:
        return None
    if parts.path.startswith("/"):
        if repo is None:
            return None
        destination = repo / unquote(parts.path).lstrip("/")
    else:
        destination = source.parent / unquote(parts.path) if parts.path else source
    return destination.resolve(), unquote(parts.fragment)
