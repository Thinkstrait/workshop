"""What workshop.pages puts into the templates, and a few filters for use by hand"""

import re
from html import unescape
from itertools import product

from django import template
from django.template.base import Node, TextNode, VariableNode
from django.template.defaulttags import IfNode
from django.utils.safestring import SafeString, mark_safe

from workshop import says

register = template.Library()


@register.simple_tag
def lang():
    """For <html lang="">"""
    return "de" if says.is_german() else "en"


@register.inclusion_tag("language.html", takes_context=True)
def language_choice(context):
    from workshop.language import here as page_of

    return {
        "languages": says.LANGUAGES.items(),
        "now": lang(),
        "page": page_of(context.get("request")),
    }


@register.filter(is_safe=True)
def here(value):
    """Days and numbers in the present language; everything else as it is"""
    if not says.is_german() or isinstance(value, (str, int)) or value is None:
        return value
    if isinstance(value, says.Named):
        return value.shown
    return (
        says.shown(value)
        if type(value).__name__ in ("Decimal", "float", "date", "datetime")
        else value
    )


@register.filter(expects_localtime=True)
def shown(value, style="Y-m-d"):
    """Like date, but the German way in German. The format is written the English way."""
    return "" if value in (None, "") else says.in_format(value, style)


@register.filter(is_safe=True)
def comma(value):
    if not says.is_german():
        return value
    text = says.comma(str(value))
    return mark_safe(text) if isinstance(value, SafeString) else text


@register.filter
def word(value):
    return says.word(value)


@register.filter
def or_word(value, text):
    """Like default, for one of our own words"""
    return value or says.word(text)


@register.filter
def words(values):
    return [says.word(value) for value in values]


class Markup(Node):
    """A tag inside a sentence"""

    child_nodelists = ("nodelist",)

    def __init__(self, label, nodelist):
        self.label, self.nodelist = label, nodelist

    def render(self, context):
        return self.nodelist.render(context)


class Part(Markup):
    """A piece of a sentence that has its own texts, like a list"""


def _between(kind, tag):
    def compiled(parser, token):
        nodelist = parser.parse((f"end{tag}",))
        parser.delete_first_token()
        return kind(token.split_contents()[1], nodelist)

    return compiled


register.tag("markup", _between(Markup, "markup"))
register.tag("part", _between(Part, "part"))


@register.tag
def say(parser, token):
    nodelist = parser.parse(("endsay",))
    parser.delete_first_token()
    return SayNode(nodelist)


PLACE = re.compile(r"\{(\w+)\}|<(/?\d+/?)>")


class SayNode(Node):
    child_nodelists = ("nodelist",)

    def __init__(self, nodelist):
        self.nodelist = nodelist
        self.names = {}  # {id of a node: how the text calls it}
        used = {}
        for node in self._values(nodelist):
            expression = str(node.filter_expression.token)
            name = re.sub(r"\W", "", expression.split("|")[0].rsplit(".", 1)[-1]) or "value"
            used[name] = used.get(name, 0) + 1
            self.names[id(node)] = name if used[name] == 1 else f"{name}{used[name]}"

    def _values(self, nodelist):
        for node in nodelist:
            if isinstance(node, VariableNode) and not _chooses(node):
                yield node
            elif isinstance(node, IfNode):
                for _, inner in node.conditions_nodelists:
                    yield from self._values(inner)

    def render(self, context):
        if not says.is_german():
            return self.nodelist.render(context)
        key, values = [], {}
        self._collect(self.nodelist, context, key, values)
        message = " ".join("".join(key).split())
        if not re.search("[A-Za-z]", PLACE.sub("", message)):
            german = message
        else:
            german = says.in_german(message) or message
        return SafeString(
            PLACE.sub(lambda match: values.get(match[1] or match[2], match[0]), german)
        )

    def _collect(self, nodelist, context, key, values):
        for node in nodelist:
            if isinstance(node, TextNode):
                key.append(node.s)
            elif isinstance(node, IfNode):
                self._collect(_chosen(node, context), context, key, values)
            elif isinstance(node, Part):
                key.append(f"{{part{node.label}}}")
                values[f"part{node.label}"] = node.render_annotated(context)
            elif isinstance(node, Markup):
                key.append(f"<{node.label}>")
                values[node.label] = node.render_annotated(context)
            elif isinstance(node, VariableNode):
                text = node.render_annotated(context)
                if id(node) in self.names:
                    name = self.names[id(node)]
                    key.append(f"{{{name}}}")
                    values[name] = text
                else:
                    key.append(unescape(text))
            else:
                node.render_annotated(context)

    def messages(self):
        """All texts that this can become, for the translation"""
        return {
            message
            for key in self._cases(self.nodelist)
            if re.search("[A-Za-z]", PLACE.sub("", message := " ".join(key.split())))
        }

    def _cases(self, nodelist):
        """All ways to go through the conditions"""
        pieces = []
        for node in nodelist:
            if isinstance(node, TextNode):
                pieces.append([node.s])
            elif isinstance(node, IfNode):
                ways = [way for _, inner in node.conditions_nodelists for way in self._cases(inner)]
                if all(condition is not None for condition, _ in node.conditions_nodelists):
                    ways.append("")
                pieces.append(list(dict.fromkeys(ways)))
            elif isinstance(node, Part):
                pieces.append([f"{{part{node.label}}}"])
            elif isinstance(node, Markup):
                pieces.append([f"<{node.label}>"])
            elif isinstance(node, VariableNode):
                name = self.names.get(id(node))
                pieces.append([f"{{{name}}}"] if name else _choices(node))
        return ["".join(way) for way in product(*pieces)]


def _filters(node):
    return [(function.__name__, args) for function, args in node.filter_expression.filters]


def _chooses(node):
    return any(name in ("pluralize", "yesno") for name, _ in _filters(node))


def _choices(node):
    for name, args in _filters(node):
        if name in ("pluralize", "yesno"):
            words = (args[0][1] if args else "s").split(",")
            return ["", *words] if name == "pluralize" and len(words) == 1 else words


def _chosen(node, context):
    for condition, nodelist in node.conditions_nodelists:
        if condition is None:
            return nodelist
        try:
            match = condition.eval(context)
        except template.VariableDoesNotExist:
            match = None
        if match:
            return nodelist
    return ()
