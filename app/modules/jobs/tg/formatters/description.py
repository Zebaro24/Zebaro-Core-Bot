"""A vacancy's description as Telegram HTML: paragraphs, headings and lists rebuilt from plain text,
the words that matter to the owner highlighted.
"""

import html
import re
from collections.abc import Callable

from app.modules.jobs.select.filter import keyword_pattern
from app.modules.jobs.select.rules import BONUS_STACK, CORE_STACK, OTHER_STACK_WORDS
from app.modules.jobs.text import BULLET

# What the description says about the stack, marked where it says it (22.10.2026): the core
# stack, the bonus one, and what may not fit — another main stack, 4+ years, senior, an English
# above B1, an office.
# Plain "go" and "lead" are English words first ("go live", "lead the feature") — left out.
_FLAG_WORDS = (
    *OTHER_STACK_WORDS, "node.js", "nodejs", "nestjs", "nest.js", "rust", "c++",
    "senior", "team lead", "tech lead", "офіс", "office", "on-site", "onsite", "hybrid", "гібрид",
)  # fmt: skip
_FLAG_EXTRA = (
    r"(?<!\d)(?:[4-9]|1\d)\s*\+?\s*(?:years?|yrs?|років|роки|рік|лет|года)",  # "5+ years", "від 4 років"
    r"\b(?:b2|c1|c2|upper[- ]intermediate)\b",
    r"\b(?:fluent|advanced)\s+english\b",
)


def _alternation(words: list[str]) -> str:
    # Longest first: "team lead" before "lead", "react.js" before "react".
    return "|".join(keyword_pattern(word) for word in sorted(set(words), key=len, reverse=True))


_HIGHLIGHT = re.compile(
    "(?P<core>{})|(?P<bonus>{})|(?P<flag>{})".format(
        _alternation([word for words in CORE_STACK.values() for word in words]),
        _alternation([word for words in BONUS_STACK.values() for word in words]),
        "|".join([_alternation(list(_FLAG_WORDS)), *_FLAG_EXTRA]),
    ),
    re.IGNORECASE,
)
# Rich messages have <mark>; plain HTML does not.
RICH_MARKS = {"core": "mark", "bonus": "b", "flag": "u"}
PLAIN_MARKS = {"core": "b", "bonus": "i", "flag": "u"}


def highlight(text: str, marks: dict[str, str] = RICH_MARKS) -> str:
    """Escape the text and wrap every stack word and red flag in its tag."""
    parts, end = [], 0
    for match in _HIGHLIGHT.finditer(text):
        tag = marks[match.lastgroup or "core"]
        parts += [html.escape(text[end : match.start()]), f"<{tag}>{html.escape(match.group())}</{tag}>"]
        end = match.end()
    parts.append(html.escape(text[end:]))
    return "".join(parts)


# Rich messages allow 32768 characters including markup; the longest real descriptions are
# ~6000. The cap only guards against a page that dumped its whole footer into the block.
RICH_DESCRIPTION_LIMIT = 12_000
PREVIEW_LIMIT = 320
# Plain messages are capped at 4096 characters after entity parsing.
PLAIN_DESCRIPTION_LIMIT = 3_000

_HEADING_MAX = 60
# A run of short lines is a list the site wrote with <br> instead of <ul> — the stack, the
# perks, the steps of the interview. Rendered as prose they become the wall of text the
# owner complained about.
_LIST_LINE_MAX = 110
_LIST_MIN_LINES = 3

# Bullets a description writes by hand, and numbered items ("1." / "1)").
_MANUAL_BULLET = re.compile(r"^[-–—*•●▪‣·]\s+")
_NUMBERED = re.compile(r"^\d{1,2}[.)]\s+")


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text.rfind("\n", 0, limit)
    if cut < limit // 2:
        cut = text.rfind(" ", 0, limit)
    return text[: cut if cut > 0 else limit].rstrip() + " …"


def _looks_like_heading(line: str) -> bool:
    return len(line) <= _HEADING_MAX and not line.endswith((".", ",", ";")) and not line.startswith(BULLET)


def _looks_like_list(lines: list[str]) -> bool:
    return len(lines) >= _LIST_MIN_LINES and all(len(line) <= _LIST_LINE_MAX for line in lines)


def _list_html(items: list[str], ordered: bool = False, escape: Callable[[str], str] = html.escape) -> str:
    tag = "ol" if ordered else "ul"
    return f"<{tag}>" + "".join(f"<li>{escape(item)}</li>" for item in items) + f"</{tag}>"


def _paragraph_blocks(paragraph: str, escape: Callable[[str], str] = html.escape) -> list[str]:
    """One paragraph of a description as rich blocks: headings, lists and prose.

    Telegram sets headings and list items apart on their own, so the more of the original
    structure survives here, the less the message looks like one block of text.
    """
    blocks: list[str] = []
    prose: list[str] = []
    items: list[str] = []
    ordered = False

    def flush() -> None:
        nonlocal ordered
        if prose:
            if len(prose) == 1 and _looks_like_heading(prose[0]):
                blocks.append(f"<h4>{escape(prose[0])}</h4>")
            elif _looks_like_list(prose):
                blocks.append(_list_html(prose, escape=escape))
            else:
                blocks.append("<p>" + "<br>".join(escape(line) for line in prose) + "</p>")
            prose.clear()
        if items:
            blocks.append(_list_html(items, ordered, escape))
            items.clear()
        ordered = False

    for line in (raw.strip() for raw in paragraph.split("\n")):
        if not line:
            continue
        item, is_ordered = _list_item(line)
        if item is not None:
            if prose or (items and is_ordered != ordered):
                flush()
            ordered = is_ordered
            items.append(item)
        else:
            if items:
                flush()
            prose.append(line)
    flush()
    return blocks


def _list_item(line: str) -> tuple[str | None, bool]:
    """The line's text without its bullet, and whether the bullet was a number."""
    if line.startswith(BULLET):
        return line[len(BULLET) :], False
    if match := _MANUAL_BULLET.match(line):
        return line[match.end() :], False
    if match := _NUMBERED.match(line):
        return line[match.end() :], True
    return None, False


def description_to_rich_html(text: str, limit: int = RICH_DESCRIPTION_LIMIT, marked: bool = False) -> str:
    """Paragraphs, lists and headings of a description (see modules/jobs/text.py).

    `marked` highlights the stack and the red flags in the text (`highlight`).
    """
    escape = highlight if marked else html.escape
    return "".join(
        block
        for paragraph in re.split(r"\n{2,}", truncate(text, limit))
        for block in _paragraph_blocks(paragraph, escape)
    )
