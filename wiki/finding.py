"""Searching in the pages of all wikis that somebody sees."""

import re
from unicodedata import normalize

from django.db.models import Case, When
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from workshop.search import fold, split_words, words_in

from .access import Wiki, visible_pages

AROUND = 80  # characters on each side of a word
MOST_PARTS = 3


def found_pages(user, text, limit):
    """Every word is in the title or in the text. Those that have all of them in the title come
    first. Each page gets .address, .excerpt and .where"""
    pages = visible_pages(user).filter(words_in(text, "title", "text")).select_related("project")
    title_first = Case(When(words_in(text, "title"), then=0), default=1)
    pages = list(pages.order_by(title_first, "key", "pk")[:limit])
    for page in pages:
        page.address = Wiki(user, page.project, None).page_address(page)
        page.excerpt = excerpt(page.text, split_words(text))
    return pages


# What only formats the text would be in the way when somebody reads a few words of it.
_FORMATTING = [
    (re.compile(r"\[\[[^\[\]\n|]*\|([^\[\]\n]+)\]\]"), r"\1"),
    (re.compile(r"\[\[([^\[\]\n]+)\]\]|\{\{([^{}\n]+)\}\}"), r"\1\2"),
    (re.compile(r"!?\[([^\[\]\n]*)\]\([^()\n]*\)"), r"\1"),
    (re.compile(r"^[ \t]*(#{1,6}\s|>|```.*$|~~~.*$)", re.MULTILINE), " "),
    (re.compile(r"\*+|__+|~~|`+"), ""),
]


def _plain(text):
    for pattern, instead in _FORMATTING:
        text = pattern.sub(instead, text)
    # The line under the head of a table
    return "\n".join(line for line in text.split("\n") if line.strip(" \t|:-") or "-" not in line)


def _folded(text):
    """In lower case like workshop.search.fold, and where each character of that came from"""
    folded, places = [], []
    for place, char in enumerate(text):
        lower = char.casefold()
        folded.append(lower)
        places += [place] * len(lower)
    return "".join(folded), [*places, len(text)]


def _places(text, words):
    """[(begin, end)] of the words in the text, in their order; overlapping ones are one"""
    folded, places = _folded(text)
    found = []
    for word in words:
        begin = folded.find(word)
        while begin >= 0 and len(found) < 2000:
            found.append((places[begin], places[begin + len(word) - 1] + 1))
            begin = folded.find(word, begin + len(word))
    together = []
    for begin, end in sorted(found):
        if together and begin <= together[-1][1]:
            together[-1] = together[-1][0], max(end, together[-1][1])
        else:
            together.append((begin, end))
    return together


def excerpt(text, words):
    """The parts of the text around the words, which are marked"""
    words = [fold(word) for word in words]
    text = normalize("NFC", text)
    plain = _plain(text)
    if not all(word in _folded(plain)[0] for word in words):
        plain = text  # it is in an address, for example
    plain = " ".join(plain.split())
    places = _places(plain, words)
    parts = []  # [begin, end, places in it]
    for begin, end in places:
        if parts and begin - AROUND <= parts[-1][1]:
            parts[-1][1] = min(end + AROUND, len(plain))
            parts[-1][2].append((begin, end))
        else:
            parts.append([max(begin - AROUND, 0), min(end + AROUND, len(plain)), [(begin, end)]])
    if not parts:  # only the title has the words
        parts = [[0, min(2 * AROUND, len(plain)), []]]
    shown = []
    for begin, end, inside in _best(parts, plain, words):
        inside = inside[:20]
        end = min(end, inside[-1][1] + AROUND) if inside else end
        begin, end = _whole_words(plain, begin, end)
        pieces, done = [], begin
        for first, last in inside:
            pieces += [(plain[done:first], plain[first:last])]
            done = last
        html = format_html_join("", "{}<mark>{}</mark>", pieces)
        shown.append(
            format_html(
                "{}{}{}{}",
                "… " if begin else "",
                html,
                plain[done:end],
                " …" if end < len(plain) else "",
            )
        )
    return mark_safe(" ".join(shown))


def _best(parts, text, words):
    """Few of them, but each word is in one if it is in the text."""
    missing, chosen = set(words), []
    for part in parts:
        inside = {word for word in missing if word in _folded(text[part[0] : part[1]])[0]}
        if inside:
            chosen.append(part)
            missing -= inside
    return (chosen or parts)[:MOST_PARTS]


def _whole_words(text, begin, end):
    """A little shorter, so that it doesn't begin or end in the middle of a word"""
    if begin and (space := text.find(" ", begin, begin + 20)) >= 0:
        begin = space + 1
    if end < len(text) and (space := text.rfind(" ", end - 20, end)) >= 0:
        end = space
    return begin, end
