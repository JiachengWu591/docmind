"""A chunk as a passage for a model to read: the answering model (P3) and the index.

A description of a picture is written by a vision model and may say things the picture does not
show. It is therefore stored apart from the words of the document (`Chunk.description`) and is
only ever put next to them with this label, after them, so that everything behind the label is
the model's (DECISIONS D-020).
"""

AI_LABEL = "【AI 生成的图片描述，不是文档里的原文】"


def passage(heading: str | None, text: str, description: str | None) -> str:
    """The heading and the words of the document, then the labelled description, if any."""
    labelled = f"{AI_LABEL}\n{description}" if description else None
    return "\n".join(part for part in (heading, text, labelled) if part)
