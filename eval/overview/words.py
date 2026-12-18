"""Way B: tell with a fixed list of words that a question is about a whole document, and which one.

Written before the questions it is measured on were seen. Plain code: the same question always gives
the same result, and nothing is sent anywhere. Its limits are the words it knows.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from pathlib import PurePath

# Stands for a file name that was found in the question.
NAME = ""

_ZH_ASK = (
    r"(?:总结|概括|概述|归纳|小结|梳理|提炼|综述|摘要|简介|概要|大意|介绍|讲讲|说说|讲解|解读|"
    r"过一遍)"
)
_ZH_NOUN = (
    r"(?:文件|文档|资料|课件|ppt|pptx|pdf|幻灯片|论文|报告|文章|图片|图|照片|相片|截图|讲义|材料|"
    r"笔记|讲稿|扫描件|全文|全篇|整篇|整份|(?:这|那|该|本|此)(?:些|个|份|本)?(?:书|内容|东西))"
)
# What may stand behind the document when still all of it is meant: "这份报告的主要内容".
_ZH_ALL = (
    r"(?:的?(?:主要|核心|大致|大概|整体|全部|所有|基本|关键)*"
    r"(?:内容|要点|重点|大意|信息|知识点|观点|意思|结构|框架|脉络|思路|主题|主旨|中心思想)"
    r"(?:是什么|有哪些)?)?"
)
_ZH_END = (
    r"(?=$|\s*[,，。.!！?？;；:：、~～)]|\s*(?:吧|呢|吗|啊|呗|讲|说|写|给|用)|"
    r"\s+(?!里|中|的|关于))"
)
_ZH_VERB = r"(?:讲|说|写|谈|介绍|讨论|描述|涉及|包含|包括|覆盖)"
_ZH_WHICH = r"(?:这|那|该|本|此|整|全|我|刚|上传)"
_LITTLE = (
    r"(?:主要|大概|大致|到底|究竟|都|是|在|具体|里面|里头|里|中|整体上|总体|基本上|一共|"
    r"，|,|\s)*"
)
_ZH_WHAT = r"(?:什么|啥)"
_ZH_DOC = rf"(?:{_ZH_NOUN}|{NAME})"

_ZH = [
    # 总结一下这份文件 / 概括《……》的主要内容。 What stands between must not lead into a part of it.
    rf"{_ZH_ASK}(?:一?下)?(?:(?!里|中的|关于|方面)[^,，。?？!！]){{0,24}}?{_ZH_DOC}{_ZH_ALL}{_ZH_END}",
    # 这份文件(主要)讲了什么 / ……有哪些要点
    rf"{_ZH_DOC}{_LITTLE}{_ZH_VERB}(?:了|的)?(?:是|些|点|的是)*(?:{_ZH_WHAT}|哪些|哪几)",
    rf"{_ZH_DOC}{_LITTLE}(?:关于|有关)(?:{_ZH_WHAT}|哪方面)",
    rf"{_ZH_DOC}{_LITTLE}的?{_LITTLE}(?:有|有的)?(?:哪些|哪几个|哪几点|几个|什么)?"
    r"(?:主要|核心|关键)?(?:内容|要点|重点|主题|主旨|大意|知识点)(?:$|[\s,，。.?？!！]|是|有|分|呢)",
    # 把这份文件总结一下 / 给这份文件写个摘要
    rf"(?:把|将|对|给){_LITTLE}(?:(?!里的|中的|关于)[^,，。?？!！]){{0,24}}?{_ZH_DOC}"
    rf"(?:做|写|来)?(?:个|一个|份|一份)?.{{0,8}}?{_ZH_ASK}",
    rf"{_ZH_DOC}的?(?:总结|概括|摘要|概要|简介|小结|大纲|概述|大意)",
    # Nothing else in it: 总结一下。 讲了什么？
    rf"^(?:请|帮我|帮忙|麻烦|你|能|可以|能不能|简单|大概|快速|\s)*{_ZH_ASK}(?:一?下)?"
    r"(?:吧|呗|\s)*[。.?？!！]*$",
    rf"^{_LITTLE}{_ZH_VERB}(?:了|的)?(?:是|些|点)*{_ZH_WHAT}[。.?？!！\s]*$",
    # 这是什么？ Only when the question begins with it.
    rf"^{_ZH_WHICH}[^,，。?？!！]{{0,4}}?(?:是什么|是啥|是关于什么){_ZH_NOUN}?[。.?？!！\s]*$",
]

_EN_ASK = (
    r"(?:summar(?:y|ies|i[sz]e|i[sz]ed|i[sz]ing)|sum up|overview|outline|gist|tl;?dr|recap|"
    r"synopsis|digest|rundown|run-through|walk me through|talk me through|explain|describe|"
    r"introduce|brief me|takeaways?|highlights?|"
    r"(?:key|main|central|core|important|major) (?:points?|ideas?|topics?|takeaways?|content|"
    r"themes?|messages?|things?|parts?|findings?|subjects?))"
)
_EN_NOUN = (
    r"(?:files?|documents?|docs?|pdfs?|papers?|slides?|slide ?decks?|decks?|reports?|lectures?|"
    r"handouts?|presentations?|notes|images?|pictures?|photos?|screenshots?|articles?|texts?|"
    r"materials?|scans?|uploads?|attachments?)"
)
_EN_DOC = rf"(?:{_EN_NOUN}\b|{NAME})"
# A few words that say which one: "the topic 3 slides". Not "the sampling methods in the slides".
_EN_SMALL = r"(?:(?!(?:in|from|on|of|about|within|inside|for|and|to|with)\b)[^\s,.?!;:]+ ){0,5}?"
_EN_LINK = r"(?:\s+(?:of|from|for|in|on|to|about))?\s+"
_EN_END = (
    r"(?=$|\s*[,.?!;:)]|"
    r"\s+(?:in|for|to|as|with|using|briefly|please|and|so|i|that|about|on|at)\b)"
)
_EN_VERB = (
    r"(?:about|cover(?:s|ed|ing)?|say(?:s|ing)?|said|talk(?:s|ing)?|discuss(?:es|ed|ing)?|"
    r"contain(?:s|ed)?|deal(?:s|ing)? with|describe[sd]?|describing|show(?:s|n|ing)?|"
    r"include[sd]?|teach(?:es|ing)?|explain(?:s|ed|ing)?|tell(?:s|ing)?|try(?:ing)?|argue[sd]?|"
    r"present(?:s|ed)?|go(?:es|ing)? over)"
)
_EN = [
    rf"\b{_EN_ASK}\b{_EN_LINK}{_EN_SMALL}{_EN_DOC}{_EN_END}",
    rf"\bwhat(?:'s|s| is| are| was| were| does| do| did)?\s+{_EN_SMALL}{_EN_DOC}\s+"
    rf"(?:\w+\s+){{0,3}}?{_EN_VERB}",
    rf"\bwhat(?:'s|s| is| are)\s+(?:\w+\s+){{0,2}}?in\s+{_EN_SMALL}{_EN_DOC}{_EN_END}",
    rf"{_EN_DOC}(?:'s)?\s+(?:\w+\s+)?(?:summary|overview|outline|gist|recap)\b",
    r"^\W*(?:please |can you |could you |quick |a |give me |the )*"
    r"(?:summary|overview|gist|tl;?dr|recap|summari[sz]e|sum up)(?: please| it| this| that)*\W*$",
    rf"\b(?:summari[sz]e|sum up|outline|recap)\s+(?:this|it|that|everything)(?: all)?{_EN_END}",
    r"\bwhat(?:'s|s| is)\s+(?:this|it|that)\s+(?:\w+ ){0,2}?(?:about|saying)\b",
    r"\bwhat(?:'s|s| is)\s+(?:this|it|that)\W*$",
]
_WHOLE = re.compile("|".join(f"(?:{pattern})" for pattern in [*_ZH, *_EN]))


def normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def _squeezed(text: str) -> str:
    """For comparing names: letters and digits only."""
    return re.sub(r"[\W_]+", "", text)


def full_name(question: str, names: Sequence[str]) -> tuple[int | None, str]:
    """The document whose file name, with or without its ending, stands in the question, and the
    question with NAME in its place. The longest name wins; two equal names say nothing."""
    found: tuple[int, int, int, int] | None = None  # length, document, start, end
    for number, name in enumerate(names):
        for wanted in (normal(name), normal(PurePath(name).stem)):
            letters = [re.escape(letter) for letter in _squeezed(wanted)]
            if len(letters) < 4:
                continue
            match = re.search(r"[\W_]*".join(letters), question)
            if match and (found is None or len(letters) > found[0]):
                found = len(letters), number, *match.span()
    if found is None:
        return None, question
    _, number, start, end = found
    same = [other for other in names if normal(other) == normal(names[number])]
    replaced = f"{question[:start]}{NAME}{question[end:]}"
    replaced = re.sub(rf"[《<\"'“‘「]\s*{NAME}", NAME, replaced)
    replaced = re.sub(rf"{NAME}\s*(?:\.\w{{2,4}})?[》>\"'”’」]", NAME, replaced)
    return (number if len(same) == 1 else None), replaced


_DIGITS = dict(zip("一二三四五六七八九", "123456789", strict=True))


def _number(text: str) -> str:
    """Chinese numerals up to 99, as people number their lectures."""
    if text.isdigit():
        return str(int(text))
    tens, ten, ones = text.rpartition("十")
    value = (_DIGITS.get(tens, "1") if ten else "") + _DIGITS.get(ones, "0" if ten else "")
    return value


# Never tell one file from another.
_USUAL = {"pdf", "ppt", "pptx", "png", "jpg", "jpeg", "the", "of", "and", "a", "in", "on", "for"}


def _parts(name: str) -> set[str]:
    stem = unicodedata.normalize("NFKC", PurePath(name).stem)
    if re.fullmatch(r"[0-9a-fA-F-]{16,}", stem):
        return set()  # a hash says nothing to people
    stem = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", stem).casefold()
    parts: set[str] = set()
    for word in re.findall(r"[a-z]+\d*|\d+|[㐀-鿿]+", stem):
        if "㐀" <= word[0] <= "鿿":
            parts |= {word[i : i + 2] for i in range(len(word) - 1)}
        elif match := re.fullmatch(r"([a-z]+)(\d+)", word):
            parts |= {match[1], f"#{int(match[2])}"}
        elif word.isdigit():
            parts.add(f"#{int(word)}")
        else:
            parts.add(word)
    return parts - _USUAL


def part_of_name(question: str, names: Sequence[str]) -> int | None:
    """The one document that the words of the question fit best: "第 3 讲的课件", "the sampling
    slides". A word that stands in many names says little. None: no name, or two fit equally."""
    asked = set(re.findall(r"[a-z]+", question))
    for run in re.findall(r"[㐀-鿿]+", question):
        asked |= {run[i : i + 2] for i in range(len(run) - 1)}
    asked |= {match[1] for match in re.finditer(r"([a-z]+)\s*[-_#]?\s*\d+", question)}
    numbered = (
        r"第\s*(\d+|[一二三四五六七八九十]+)\s*(?:讲|周|章|课|节|次|个|篇|份|部分|单元)",
        r"[a-z]+\s*[-_#]?\s*(\d+)\b",
    )
    for pattern in numbered:
        asked |= {f"#{_number(number)}" for number in re.findall(pattern, question)}
    parts = [_parts(name) for name in names]
    common = Counter(part for each in parts for part in each)
    scores = [sum(1 / common[part] for part in each & asked) for each in parts]
    best = max(scores, default=0.0)
    if best < 0.5 or scores.count(best) > 1:
        return None
    return scores.index(best)


def whole_document(question: str, names: Sequence[str]) -> tuple[bool, int | None]:
    """Whether the question is about a whole document, and which of `names`. None: cannot tell."""
    asked = normal(question).strip()
    named, replaced = full_name(asked, names)
    if not _WHOLE.search(replaced):
        return False, None
    if len(names) == 1:
        return True, 0
    return True, named if named is not None else part_of_name(asked, names)
