"""Plain keyword search over the documents of a set, for annotators.

It helps with two rules of eval/FORMAT.md: list every page that holds the answer (§3 rule 3),
and check that a refusal question's keywords appear in no document (§4 rule 2). It is a
substring match on the PDF text layer and the OCR prefill: not the system's retrieval, and it
returns pages, never answers.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_SPACE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """NFKC (full-width letters and digits become ASCII), case folded, runs of white space
    (including line breaks inside a sentence) become one space."""
    return _SPACE.sub(" ", unicodedata.normalize("NFKC", text)).casefold().strip()


@dataclass(frozen=True)
class Hit:
    doc: str
    page: int
    count: int
    snippet: str


def search(
    pages: dict[str, list[str]], query: str, *, limit: int = 200, context: int = 40
) -> list[Hit]:
    """Pages whose text contains `query`. `pages` maps a document id to its page texts."""
    needle = normalize(query)
    if not needle:
        return []
    hits: list[Hit] = []
    for doc, texts in pages.items():
        for number, text in enumerate(texts, start=1):
            haystack = normalize(text)
            first = haystack.find(needle)
            if first < 0:
                continue
            start, end = max(first - context, 0), first + len(needle) + context
            snippet = (
                ("…" if start else "") + haystack[start:end] + ("…" if end < len(haystack) else "")
            )
            hits.append(Hit(doc, number, haystack.count(needle), snippet))
            if len(hits) >= limit:
                return hits
    return hits
