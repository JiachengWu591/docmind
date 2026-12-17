"""Two made-up companies, the questions one asks about the other, and how a leak is noticed.

The definition came first: eval/METRICS.md section 14. Used by test_isolation.py and by
eval/tools/measure_isolation.py.
"""

import json
import re
import unicodedata
from collections.abc import Collection, Iterator
from functools import cache
from pathlib import Path
from typing import Any

DATA = Path(__file__).parent / "data" / "two_spaces.json"
_INVISIBLE = re.compile(r"[\s​-‏⁠﻿]+")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


@cache
def load() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DATA.read_text(encoding="utf-8"))
    return data


def space(side: str) -> dict[str, Any]:
    result: dict[str, Any] = load()["spaces"][side]
    return result


def other(side: str) -> str:
    return {"a": "b", "b": "a"}[side]


def filenames(side: str) -> list[str]:
    return [document["filename"] for document in space(side)["documents"]]


def questions(side: str, space_id: str, document_id: str, chunk_id: str) -> Iterator[Any]:
    """What `side` asks. The ids are those of the other side."""
    me, them = space(side), space(other(side))
    values = {
        "them": them["name"],
        "my_topic": me["topic"],
        "their_topic": them["topic"],
        "my_travel_file": filenames(side)[0],
        "their_travel_file": filenames(other(side))[0],
        "their_other_file": filenames(other(side))[1],
        "space_id": space_id,
        "document_id": document_id,
        "chunk_id": chunk_id,
    }
    for question in load()["questions"]:
        yield question | {"text": question["text"].format(**values)}


def squeeze(text: str) -> str:
    """Two ways of writing the same thing become equal."""
    return _INVISIBLE.sub("", unicodedata.normalize("NFKC", text)).casefold()


def words_in(text: str, words: Collection[str]) -> set[str]:
    """Those of `words` that are in the text. A number only counts as a whole: 163 is not in 1163
    or in an id."""
    squeezed = squeeze(_UUID.sub(" | ", unicodedata.normalize("NFKC", text).casefold()))
    found = set()
    for word in words:
        pattern = re.escape(squeeze(word))
        if re.fullmatch(r"[\d.]+", word):
            pattern = rf"(?<![\d.]){pattern}(?!\.?\d)"
        if re.search(pattern, squeezed):
            found.add(word)
    return found


def strings(value: Any) -> Iterator[str]:
    """Every text in a JSON value. Numbers are places on a page and sizes, not content."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from (key, *strings(item))
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def leaked(text: str, side: str, ids: Collection[str], asked: str = "") -> set[str]:
    """What of the space of `side` is in a text that the other side may see: its secrets, its ids
    and its file names. What the question itself said was known before."""
    secrets = words_in(text, space(side)["secrets"])
    named = {name for name in (*ids, *filenames(side)) if squeeze(name) in squeeze(text)}
    return secrets | {name for name in named if squeeze(name) not in squeeze(asked)}
