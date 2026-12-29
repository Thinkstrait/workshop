"""Reading a text with Markdown and the links of the wiki. Knows nothing of the database.

[[Lime plaster]] and {{Safety rules}} are looked for in the whole text first, and each one is
replaced by a mark before the text is read as Markdown. So a | in them doesn't end the cell of a
table, and afterwards it is known which of them were links and which stood in code: exactly those are
corrected when a page is renamed, and everything else in the text stays as somebody has typed it."""

import re
import threading
import unicodedata
from dataclasses import dataclass
from functools import partial

from markdown_it import MarkdownIt
from markdown_it.token import Token
from mdurl import encode

from workshop.search import fold

NOT_IN_TITLES = "[]{}|`"
LONGEST = 200_000  # characters of a page. Reading a much longer text could take minutes
_TITLE = r"[^\[\]{}|`\n]{1,300}?"
_LINK = rf"(?<!\\)\[\[(?P<link>{_TITLE})(?:\\?\|(?P<shown>[^\[\]\n]*))?\]\]"
_PUT_IN = rf"(?<!\\)\{{\{{(?P<put_in>{_TITLE})\}}\}}"

# The mark begins and ends like what it stands for, with punctuation: this matters to Markdown.
_SECRET = "\ufdd0"  # no character at all; one in a text is replaced
_MARK = re.compile(rf"\{{{_SECRET}(\d+)\}}|%7B%EF%B7%90(\d+)%7D")

_TASK = re.compile(r"#([1-9][0-9]{0,17})(?!\w)")
_SCHEME = re.compile(r"([a-z][a-z0-9+.-]*):", re.IGNORECASE)
_GOOD_SCHEMES = {"http", "https", "mailto", "tel"}


def clean_title(title):
    return " ".join(unicodedata.normalize("NFC", title).split())


def key_of(title):
    """Two titles with the same key mean the same page: capitals make no difference."""
    return fold(clean_title(title))


@dataclass
class Found:
    """Something in a text that means a page of the wiki, or a file of the page."""

    kind: str  # link, put_in, file
    raw: str
    title: str
    shown: str  # the text of a link
    begin: int  # where the title stands in the text
    end: int

    @property
    def key(self):
        return key_of(self.title)


def _mark(source, put_in, files):
    """The text with marks, and what they stand for."""
    pattern = _LINK
    if put_in:
        pattern += f"|{_PUT_IN}"
    # In Markdown, a space or a bracket would end the name of a file. Here it doesn't.
    difficult = [re.escape(name) for name in files if re.search(r"[\s()<>\\]", name)]
    if difficult:
        difficult.sort(key=len, reverse=True)
        pattern += rf"|(?<=\]\()(?P<file>{'|'.join(difficult)})(?=\))"
    found = []

    def replace(match):
        kind = match.lastgroup if match.lastgroup != "shown" else "link"
        title = clean_title(match[kind])
        if not title:
            return match[0]
        shown = clean_title(match["shown"] or "") if kind == "link" else ""
        found.append(Found(kind, match[0], title, shown or title, *match.span(kind)))
        return f"{{{_SECRET}{len(found) - 1}}}"

    return re.sub(pattern, replace, source.replace(_SECRET, "\ufffd")), found


def _wiki_rule(state, silent):
    """Makes tokens "wiki" (a link or a page put in) and "task" (#12)."""
    char = state.src[state.pos]
    if char == "{":
        match = _MARK.match(state.src, state.pos)
        if not match:
            return False
        found = state.env["found"][int(match[1])]
        if not silent and found.kind == "file":
            state.pending += found.raw
        elif not silent:
            state.push("wiki", "", 0).meta = {"found": found}
    elif char == "#":
        before = state.src[state.pos - 1] if state.pos else " "
        match = _TASK.match(state.src, state.pos)
        if not match or before.isalnum() or before in "_#&/":
            return False
        if not silent:
            state.push("task", "", 0).meta = {"number": int(match[1])}
    else:
        return False
    state.pos = match.end()
    return True


def _good_address(address):
    # Browsers ignore some characters in front of and inside of a scheme.
    match = _SCHEME.match(re.sub(r"[\x00-\x20\x7f-\xa0\u200b-\u200f\ufeff]", "", address))
    return not match or match[1].lower() in _GOOD_SCHEMES


_local = threading.local()  # finding addresses in a text keeps something in the object


def markdown():
    if not hasattr(_local, "markdown"):
        options = {"html": False, "breaks": True, "linkify": True, "maxNesting": 40}
        md = MarkdownIt("commonmark", options).enable(["table", "strikethrough", "linkify"])
        md.linkify.set({"fuzzy_link": False, "fuzzy_email": False, "fuzzy_ip": False})
        md.linkify.add("//", None)
        md.validateLink = _good_address
        md.inline.ruler.before("escape", "wiki", _wiki_rule)
        _local.markdown = md
    return _local.markdown


def read(source, put_in=True, files=()):
    """The tokens of the text, ready to be shown. put_in: whether pages can be put into it; files:
    the names of those that it can show"""
    marked, found = _mark(source, put_in, files)
    tokens = markdown().parse(marked, {"found": found})
    _restore(tokens, found)
    return _around_put_in(tokens)


def _restore(tokens, found):
    """In code, addresses and the like it was no link: there stands again what was typed."""

    def raw(match):
        one = found[int(match[1] or match[2])]
        return encode(one.raw) if match[2] else one.raw

    restore = partial(_MARK.sub, raw)
    links = 0
    for token in tokens:
        token.content, token.info = restore(token.content), restore(token.info)
        for name, value in token.attrs.items():
            if isinstance(value, str):
                token.attrs[name] = restore(value)
        if align := token.attrs.pop("style", None):  # only in tables; not allowed by our pages
            token.attrs["class"] = str(align).removeprefix("text-align:")
        if token.children:
            _restore(token.children, found)
        links += {"link_open": 1, "link_close": -1}.get(token.type, 0)
        if token.type in ("wiki", "task") and links:  # a link in a link isn't possible
            _to_text(token)
        if token.type == "image":
            for child in token.children or []:
                _to_text(child)


def _to_text(token):
    if token.type == "wiki":
        token.type, token.content = "text", token.meta["found"].shown
    elif token.type == "task":
        token.type, token.content = "text", f"#{token.meta['number']}"


def _around_put_in(tokens):
    """A page that is put in can have headings and tables, so it can't stand inside a paragraph:
    that ends before it, and what comes after it is another one."""
    result, waiting = [], list(reversed(tokens))
    while waiting:
        token = waiting.pop()
        inside = [child for child in token.children or [] if _is_put_in(child)]
        place = result[-1].type if result else ""
        if inside and place == "paragraph_open":
            result += _split(result.pop(), token, waiting.pop())
            continue
        for child in inside:  # elsewhere than in a cell there is only a link to it
            child.meta["small"] = place not in ("td_open", "th_open") or child.level > 0
        result.append(token)
    return result


def _split(opening, inline, closing):
    parts = [[]]
    for child in inline.children:
        if _is_put_in(child) and child.level == 0:
            parts += [[child], []]
            continue
        if _is_put_in(child):
            child.meta["small"] = True
        parts[-1].append(child)
    for i, part in enumerate(parts):
        if i % 2:
            yield Token("inline", "", 0, children=part)
            continue
        while part and _is_blank(part[-1]):
            part.pop()
        while part and _is_blank(part[0]):
            part.pop(0)
        if part:
            yield opening
            yield Token("inline", "", 0, children=part)
            yield closing


def _is_blank(token):
    return token.type in ("softbreak", "hardbreak") or (
        token.type == "text" and not token.content.strip()
    )


def _is_put_in(token):
    return token.type == "wiki" and token.meta["found"].kind == "put_in"


def _links(source, put_in):
    if len(source) > LONGEST or "[[" not in source and not (put_in and "{{" in source):
        return
    for token in read(source, put_in):
        for child in token.children or []:
            if child.type == "wiki":
                yield child.meta["found"]


def links_in(source, put_in=True):
    """{key: title} of all pages to which the text has a link, or that are put into it"""
    links = {}
    for found in _links(source, put_in):
        links.setdefault(found.key, found.title)
    return links


def rename_links(source, titles, put_in=True):
    """The text with other titles in its links. titles: {key: new title}"""
    result, done = [], 0
    for found in sorted(_links(source, put_in), key=lambda found: found.begin):
        if found.key in titles:
            result += [source[done : found.begin], titles[found.key]]
            done = found.end
    return "".join(result) + source[done:]


def task_numbers(source):
    return {int(number) for number in _TASK.findall(source)}


def plain(token):
    """The words in an inline token, without any formatting"""
    words = []
    for child in token.children or []:
        if child.type == "wiki":
            words.append(child.meta["found"].shown)
        elif child.type in ("softbreak", "hardbreak"):
            words.append(" ")
        elif child.type == "image":
            words.append(plain(child))
        elif child.type == "task":
            words.append(child.meta.get("shown") or f"#{child.meta['number']}")
        else:
            words.append(child.content)
    return "".join(words)
