"""Finds the texts in the templates, so that nobody has to mark them for the translation.

Whatever stands in a template outside of tags is a text of ours; what people have written always comes
out of a variable. The Loader puts {% say %} around each text before Django reads the template. A text
is as long as a sentence: it goes over variables, over {% if %} and over tags inside a line like <b> or
<a>, and ends at a tag like <p> or <td>. In English a page comes out exactly as it is written. In
German the text is looked up in german.json: variables are {like_this} there, and tags inside
a line are numbered: "Hours of <1>{name}</1>". Of an {% if %} the key has the branch that is shown, so each
case can have its own sentence.

Also the attributes in ATTRIBUTES are texts. In all of these places days and numbers are written
the German way; elsewhere in the source of a page they stay as they are for app.js."""

import re

from django.template.loaders.filesystem import Loader as FilesystemLoader

INLINE = {
    "a",
    "abbr",
    "b",
    "br",
    "code",
    "em",
    "i",
    "kbd",
    "small",
    "span",
    "strong",
    "sub",
    "sup",
    "time",
}
VOID = {"br"}
RAW = {"script", "style", "pre"}
ATTRIBUTES = "title|placeholder|aria-label|aria-description|alt|label|data-confirm|data-keep|data-label|data-label-before|data-gone"
MOST_CASES = 12

TEMPLATE_CODE = r"\{%.*?%\}|\{\{.*?\}\}|\{#.*?#\}"
TOKEN = re.compile(
    rf"(?P<comment>\{{%\s*comment\s*%\}}.*?\{{%\s*endcomment\s*%\}}|\{{#.*?#\}}|<!--.*?-->|<!doctype[^>]*>)"
    rf"|(?P<verbatim>\{{%\s*verbatim\s*%\}}.*?\{{%\s*endverbatim\s*%\}})"
    r"|(?P<classes>\{%\s*block (?:body|width)\s*%\}.*?\{%\s*endblock\s*%\})"
    r"|(?P<block>\{%.*?%\})"
    r"|(?P<var>\{\{.*?\}\})"
    rf"|(?P<tag></?[a-zA-Z](?:{TEMPLATE_CODE}|\"(?:{TEMPLATE_CODE}|[^\"])*\"|[^>\"])*>)",
    re.DOTALL,
)
ATTRIBUTE = re.compile(
    rf"(?<=\s)({ATTRIBUTES})=\"((?:{TEMPLATE_CODE}|[^\"{{]|\{{(?![%{{#]))*)\"", re.DOTALL
)
LETTERS = re.compile(r"[A-Za-z]{2,}|\b[a-zA-Z]\b")


class Node:
    """kind: text, var, element (a tag inside a line), if, for, or break"""

    def __init__(self, kind, source="", children=(), end="", branches=()):
        self.kind, self.source, self.children, self.end = kind, source, list(children), end
        self.branches = list(branches)  # of an if: [(the tag, its children)]

    @property
    def breaks(self):
        inside = self.children + [one for _, some in self.branches for one in some]
        return self.kind == "break" or any(one.breaks for one in inside)

    @property
    def cases(self):
        if self.kind == "if":
            has_else = any("else" in tag.split() for tag, _ in self.branches)
            return sum(_cases(some) for _, some in self.branches) + (not has_else)
        if self.kind == "element":
            return _cases(self.children)
        if self.kind == "var" and _choosing(self.source):
            return 2
        return 1


def _cases(nodes):
    number = 1
    for node in nodes:
        number *= node.cases
    return number


def _choosing(source):
    """{{ count|pluralize }} is a piece of the text, not a value."""
    return "|pluralize" in source or "|yesno" in source


def _tokens(source):
    at, raw_until = 0, None
    for match in TOKEN.finditer(source):
        if match.start() > at:
            yield ("raw" if raw_until else "text"), source[at : match.start()]
        at = match.end()
        kind, text = match.lastgroup, match[0]
        if kind == "tag":
            name = re.match(r"</?([a-zA-Z0-9]+)", text)[1].lower()
            if raw_until:
                if text.startswith("</") and name == raw_until:
                    raw_until = None
                yield "raw", text
                continue
            if name in RAW and not text.startswith("</"):
                raw_until = name
            yield "tag", text
        elif raw_until or kind in ("comment", "verbatim", "classes"):
            yield "raw", text
        else:
            yield kind, text
    if at < len(source):
        yield "text", source[at:]


def _word(source):
    return source[2:-2].split()[0]


class _Reader:
    def __init__(self, source, in_attribute=False):
        if in_attribute:
            self.tokens = [t for t in _tokens(source)]
        else:
            self.tokens = list(_tokens(source))
        self.at = 0

    def nodes(self, ends=()):
        """Until one of these tags. ends: (kind, names)"""
        found = []
        while self.at < len(self.tokens):
            kind, text = self.tokens[self.at]
            if self._is_end(kind, text, ends):
                return found
            self.at += 1
            if kind in ("text", "var"):
                found.append(Node(kind, text))
            elif kind == "raw":
                found.append(
                    Node("break" if text.startswith(("<", "{% verbatim")) else "code", text)
                )
            elif kind == "block":
                found += self._block(text)
            else:
                found += self._tag(text)
        return found

    @staticmethod
    def _is_end(kind, text, ends):
        if kind == "block":
            return _word(text) in ends
        if kind == "tag" and text.startswith("</"):
            return text[1:-1].strip().lower() in ends
        return False

    def _block(self, text):
        name = _word(text)
        begin = self.at
        if name == "if":
            branches, tag = [], text
            while True:
                some = self.nodes(("elif", "else", "endif"))
                branches.append((tag, some))
                if self.at >= len(self.tokens):
                    break
                tag = self.tokens[self.at][1]
                if self.tokens[self.at][0] != "block":  # a tag that was opened outside of the if
                    break
                self.at += 1
                if _word(tag) == "endif":
                    node = Node("if", branches=branches, end=tag)
                    if not node.breaks:
                        return [node]
                    flat = []
                    for one, some in branches:
                        flat += [Node("break", one), *some]
                    return [*flat, Node("break", tag)]
            self.at = begin
            return [Node("break", text)]
        if name == "for":
            some = self.nodes(("empty", "endfor"))
            if self.at < len(self.tokens) and _word(self.tokens[self.at][1]) == "endfor":
                node = Node("for", text, some, self.tokens[self.at][1])
                if not node.breaks:
                    self.at += 1
                    return [node]
            self.at = begin
        return [Node("break", text)]

    def _tag(self, text):
        name = re.match(r"</?([a-zA-Z0-9]+)", text)[1].lower()
        if name not in INLINE or text.startswith("</"):
            return [Node("break", text)]
        if name in VOID:
            return [Node("element", text)]
        begin = self.at
        some = self.nodes((f"/{name}", "elif", "else", "endif", "endfor", "empty", "endblock"))
        if self.at < len(self.tokens) and self.tokens[self.at][0] == "tag":
            node = Node("element", text, some, self.tokens[self.at][1])
            if not node.breaks:
                self.at += 1
                return [node]
        self.at = begin
        return [Node("break", text)]


def _attributes(tag):
    """The texts in the attributes of a tag"""
    return ATTRIBUTE.sub(lambda m: f'{m[1]}="{_write(_Reader(m[2], True).nodes())}"', tag)


DATE = re.compile(r"\|date:")
# What is called like this is one of our own words, though it comes out of a variable
WORDS = (
    "kind state role get_kind_display get_reason_display get_state_display event result answer "
    "without_answer suggested_time suggested_money simple simple_status colour aspect priority lanes "
    "comparison zoom status side why give"
).split()
WORD = re.compile(rf"^\s*(?!texts\.)((?:\w+\.)*(?:{'|'.join(WORDS)}))(?=\s*(?:\||$))")
NAMED = re.compile(r"\b(status|type|own)\.name\b")
LITERAL = re.compile(r"\|default:(?=\"[^\"]*[A-Za-z])")
PASSED = re.compile(r"\b(button|hint|empty|heading|title|note|what)=(\"[^\"]*[A-Za-z][^\"]*\")")


def _var(source):
    """Days and numbers as people read them"""
    if _choosing(source):
        return source
    inner = DATE.sub("|shown:", source[2:-2].rstrip())
    inner = LITERAL.sub("|or_word:", NAMED.sub(r"\1.shown", inner))
    inner = WORD.sub(r" \1|word", inner)
    inner = re.sub(r"\|(filesizeformat|floatformat(:\"[^\"]*\")?)", r"|\1|comma", inner)
    return "{{" + inner + "|here }}"


def _has_text(nodes):
    return any(
        one.kind == "text" and LETTERS.search(re.sub(r"&#?\w+;", "", one.source)) for one in nodes
    )


def _write(nodes):
    """The template again, with the marks"""
    out, run = [], []
    for node in [*nodes, None]:
        if node and node.kind != "break":
            run.append(node)
            continue
        out.append(_run(run))
        run = []
        if node:
            source = node.source
            if source.startswith("{% include"):
                source = PASSED.sub(r"\1=\2|word", source)
            out.append(_attributes(source) if source.startswith("<") else source)
    return "".join(out)


def _run(nodes):
    if not _has_text(nodes):
        return "".join(_alone(one) for one in nodes)
    # What is around the text isn't part of it: spaces, and lines of code before and after.
    before, after = "", ""
    if nodes[0].kind == "text":
        text = nodes[0].source
        before, nodes[0] = text[: len(text) - len(text.lstrip())], Node("text", text.lstrip())
    if nodes[-1].kind == "text":
        text = nodes[-1].source
        after, nodes[-1] = text[len(text.rstrip()) :], Node("text", text.rstrip())
    many = _cases(nodes) > MOST_CASES
    counter = [0]
    return f"{before}{{% say %}}{''.join(_inside(one, counter, many) for one in nodes)}{{% endsay %}}{after}"


def _alone(node):
    """A piece that isn't part of a sentence"""
    if node.kind == "var" and "|yesno" in node.source:
        return "{{" + node.source[2:-2].rstrip() + "|word }}"
    if node.kind == "var":
        return _var(node.source)
    if node.kind == "if":
        return "".join(tag + _write(some) for tag, some in node.branches) + node.end
    if node.kind in ("element", "for"):
        source = _attributes(node.source) if node.kind == "element" else node.source
        return source + _write(node.children) + node.end
    return node.source


def _inside(node, counter, many):
    if node.kind == "var":
        return _var(node.source)
    if node.kind == "element":
        counter[0] += 1
        number, begin = counter[0], _attributes(node.source)
        if not node.end:
            return f"{{% markup {number}/ %}}{begin}{{% endmarkup %}}"
        inside = "".join(_inside(one, counter, many) for one in node.children)
        return (
            f"{{% markup {number} %}}{begin}{{% endmarkup %}}{inside}"
            f"{{% markup /{number} %}}{node.end}{{% endmarkup %}}"
        )
    if node.kind == "for" or (node.kind == "if" and many):
        counter[0] += 1
        return f"{{% part {counter[0]} %}}{_alone(node)}{{% endpart %}}"
    if node.kind == "if":
        return (
            "".join(
                tag + "".join(_inside(one, counter, many) for one in some)
                for tag, some in node.branches
            )
            + node.end
        )
    return node.source


def marked(source):
    return _write(_Reader(source).nodes())


class Loader(FilesystemLoader):
    def get_contents(self, origin):
        source = super().get_contents(origin)
        return (
            source if origin.name.endswith("_de.html") else marked(source)
        )  # that is German already
