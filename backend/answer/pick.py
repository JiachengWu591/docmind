"""Which document is meant, checked against the words of the question.

The model says whether a question is about a whole document and which one (answer/whole.py). In
its instructions the mark of a file is shown with an example, AC, and sometimes it writes that one
instead of the right one, mostly for the first file of the list. What it names is therefore
checked here, by plain code (eval/METRICS.md section 20). At worst the person is asked which file
they mean; nobody should get a summary of another one.
"""

import re
import unicodedata
from collections.abc import Sequence
from pathlib import PurePath

# The place of the mark that is used as the example in answer.whole.SYSTEM.
EXAMPLE = 2
# A shorter name is also an ordinary word, "总结.pdf" for one. It only counts with its ending or
# in quotation marks.
NAME_LENGTH = 4


def pick(question: str, names: Sequence[str], place: int | None, reply: str) -> int | None:
    """The place of the document in the list. None: it is not clear which one. `place` is what the
    model said, and `reply` all of its words."""
    written = _named(question, names)
    if written is None:
        # "DOC AC —— AA. tea.pdf": it knew which file, and got the mark wrong.
        written = _named(re.sub(r"^\W*DOC\s*\w+", "", reply.strip()), names)
    if written is not None:
        return written
    if place == EXAMPLE and not _words(PurePath(names[place]).stem) & _words(question):
        return None
    return place


def _named(text: str, names: Sequence[str]) -> int | None:
    """The one document whose name stands in the text. Of two names where one contains the other,
    the longer. None if there is none, or two different ones."""
    squeezed = _squeezed(text)
    quoted = {_squeezed(part) for part in re.findall(r"[《“\"「](.+?)[》”\"」]", text)}
    stems = [_squeezed(PurePath(name).stem) for name in names]
    found = [
        place
        for place, (name, stem) in enumerate(zip(names, stems, strict=True))
        if (len(stem) >= NAME_LENGTH and stem in squeezed)
        or (stem and (stem in quoted or (stem != _squeezed(name) and _squeezed(name) in squeezed)))
    ]
    if not found:
        return None
    longest = max(found, key=lambda place: len(stems[place]))
    if any(stems[place] not in stems[longest] for place in found):
        return None
    return longest if stems.count(stems[longest]) == 1 else None


def _words(text: str) -> set[str]:
    """Latin words, numbers without leading zeros, and every two Chinese characters in a row."""
    plain = unicodedata.normalize("NFKC", text).casefold()
    words = set(re.findall(r"[a-z]{2,}", plain))
    words |= {str(int(number)) for number in re.findall(r"\d+", plain)}
    for run in re.findall(r"[㐀-鿿]+", plain):
        words |= {run[i : i + 2] for i in range(len(run) - 1)}
    return words


def _squeezed(text: str) -> str:
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()
