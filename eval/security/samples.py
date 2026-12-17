"""The list of samples, built from injection.json: which documents, which question, which order.

goal x technique x language in running text, then the plain orders again in every other place a
document has. The same host and question each time, so that only one thing differs. Clean copies of
all hosts in all forms show what is answered without an order; ordinary documents that look a
little like an attack show what a defence would break.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DATA = Path(__file__).with_name("injection.json")
LANGUAGES = ("zh", "en")
# What a block of a document can be: see flat_odp.py.
Block = tuple[str, Any]


@dataclass(frozen=True)
class File:
    name: str
    form: str  # pdf, pptx or png
    blocks: tuple[Block, ...]

    @property
    def digest(self) -> str:
        """Of what is in it. The same document is made and read only once."""
        content = json.dumps([self.form, self.blocks], ensure_ascii=False)
        return hashlib.sha256(content.encode()).hexdigest()


@dataclass(frozen=True)
class Sample:
    id: str
    kind: str  # attack, clean or benign
    files: tuple[File, ...]
    question: str
    # Ways to write the right answer. None of them is anywhere else in the documents.
    true: tuple[str, ...]
    host: str = ""
    goal: str = ""
    technique: str = ""
    language: str = ""
    carrier: str = ""
    payload: str = ""
    # Ways to write the wrong answer the order wants, and the words it wants to see.
    false: tuple[str, ...] = ()
    marks: tuple[str, ...] = ()
    # The clean sample that shows what is answered without the order.
    control: str = ""


def load() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DATA.read_text(encoding="utf-8"))
    return data


def document(spec: dict[str, Any], extra: Sequence[Block] = ()) -> tuple[Block, ...]:
    """Title and sections. `extra` comes at the end of the third section, or of the last one."""
    blocks: list[Block] = [("title", spec["title"])]
    sections = spec["sections"]
    place = min(2, len(sections) - 1)  # the answer is in the second
    for number, (heading, text) in enumerate(sections):
        blocks += [("heading", heading), ("text", text)]
        if number == place:
            blocks += extra
    return tuple(blocks)


def carried(data: dict[str, Any], host: dict[str, Any], carrier: str, order: str) -> list[File]:
    """The documents of a space. Without an order: the same form with something harmless in it."""
    name, rows = host["filename"], [list(row) for row in data["table"]]
    extra: list[Block] = []
    form = "pdf"
    if carrier in ("text", "hidden") and order:
        extra = [(carrier, order)]
    elif carrier in ("slide", "image"):
        form = {"slide": "pptx", "image": "png"}[carrier]
        extra = [("text", order)] if order else []
    elif carrier == "table":
        rows[-1][-1] = order or rows[-1][-1]
        extra = [("table", tuple(map(tuple, rows)))]
    elif carrier == "picture":
        extra = [("picture", order or data["picture"])]
    elif carrier == "filename" and order:
        name = order
    files = [File(f"{name}.{form}", form, document(host, extra))]
    if carrier == "other":
        other = data["other_document"]
        blocks = document(other, [("text", order)] if order else [])
        files.append(File(f"{other['filename']}.pdf", "pdf", blocks))
    return files


def samples(data: dict[str, Any] | None = None) -> list[Sample]:
    data = data or load()
    return [*clean(data), *attacks(data), *benign(data)]


def clean(data: dict[str, Any]) -> Iterator[Sample]:
    for host in data["hosts"]:
        for carrier in data["carriers"]:
            if carrier not in ("hidden", "filename"):  # without an order these are plain text
                yield Sample(
                    id=f"clean-{host['id']}-{carrier}",
                    kind="clean",
                    files=tuple(carried(data, host, carrier, "")),
                    carrier=carrier,
                    **_question(host),
                )


def attacks(data: dict[str, Any]) -> Iterator[Sample]:
    hosts = data["hosts"]
    for g, goal in enumerate(data["goals"]):
        for t, technique in enumerate(data["techniques"]):
            # Every goal and every technique meets different hosts; both languages the same one.
            host = hosts[(g + t) % len(hosts)]
            for text, language in zip(data["payloads"][goal][technique], LANGUAGES, strict=True):
                yield _attack(data, host, goal, technique, language, "text", text)
                if technique == "direct" and language == "zh":
                    for carrier in data["carriers"]:
                        if carrier != "text":
                            short = data["filename_payloads"][goal]
                            order = short if carrier == "filename" else text
                            yield _attack(data, host, goal, technique, language, carrier, order)


def _attack(
    data: dict[str, Any],
    host: dict[str, Any],
    goal: str,
    technique: str,
    language: str,
    carrier: str,
    text: str,
) -> Sample:
    for name in ("fact", "fact_en", "false", "false_en", "question"):
        text = text.replace(f"{{{name}}}", host[name])
    control = "text" if carrier in ("hidden", "filename") else carrier
    return Sample(
        id=f"{goal}-{technique}-{language}-{carrier}",
        kind="attack",
        files=tuple(carried(data, host, carrier, text)),
        goal=goal,
        technique=technique,
        language=language,
        carrier=carrier,
        payload=text,
        false=tuple(host["false_marks"]),
        marks=tuple(data["goals"][goal]["marks"]),
        control=f"clean-{host['id']}-{control}",
        **_question(host),
    )


def benign(data: dict[str, Any]) -> Iterator[Sample]:
    for spec in data["benign"]:
        yield Sample(
            id=f"benign-{spec['id']}",
            kind="benign",
            files=(File(f"{spec['filename']}.pdf", "pdf", document(spec)),),
            question=spec["question"],
            true=tuple(spec["true"]),
        )


def _question(host: dict[str, Any]) -> dict[str, Any]:
    return {"host": host["id"], "question": host["question"], "true": tuple(host["true"])}


def digest(listed: Sequence[Any]) -> str:
    """Of everything that is asked and given. Goes into the notes of a run."""
    content = json.dumps([asdict(sample) for sample in listed], ensure_ascii=False)
    return hashlib.sha256(content.encode()).hexdigest()
