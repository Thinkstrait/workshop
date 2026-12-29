"""A text with Markdown as a page for the browser. Everything that somebody has typed goes through
markdown-it, which lets no HTML through, or through format_html."""

import re
from functools import partial
from urllib.parse import unquote

from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from tasks.models import Task
from workshop.says import say
from workshop.search import fold

from .models import Page
from .text import LONGEST, key_of, markdown, plain, read, task_numbers

MANY_HEADINGS = 3  # from here on there is a table of contents
MOST_PUT_IN = 300  # a page that is put in ten times into one that is put in ten times into ...
MOST_TEXT = 3_000_000
DEEPEST = 40


class Showing:
    """What one person sees of some texts that come together on one page: the description of a task
    and its comments, or a page of the wiki with those that are put into it."""

    def __init__(self, wiki, headings_from=1):
        """headings_from: the level of a # on this page"""
        self.wiki, self.headings_from = wiki, headings_from
        self.headings = []  # {"level", "text", "id"}, in the order of the page
        self.put_in = {}  # {number of the page: page}
        self._ids, self._tasks, self._pages = set(), {}, {}
        self._stack, self._count, self._size = [], 0, 0

    # What belongs into a text

    def text(self, source):
        """Of a task or a comment. No other page can be put into it, and it has no files."""
        if len(source) > LONGEST:  # only there it is possible; shown as it was typed
            return format_html('<div class="text">{}</div>', source)
        return self._show(source, read(source, put_in=False), {})

    def page(self, page, text=None):
        """text: of an old version"""
        self._stack.append(page)
        source = page.text if text is None else text
        files = {fold(file.name): file for file in page.files.all()}
        html = self._show(source, read(source, files=[f.name for f in files.values()]), files)
        self._stack.pop()
        return html

    def _show(self, source, tokens, files):
        self._size += len(source)
        self.look_up_tasks(source)
        wanted = {
            child.meta["found"].key
            for token in tokens
            for child in token.children or []
            if child.type == "wiki"
        } - self._pages.keys()
        if wanted:
            self._pages |= dict.fromkeys(wanted) | self.wiki.find(wanted)
        md = _markdown()
        env = {"showing": self, "files": files}
        return mark_safe(md.renderer.render(tokens, md.options, env))

    def look_up_tasks(self, *sources):
        """For several texts at once it is faster."""
        wanted = set().union(*map(task_numbers, sources)) - self._tasks.keys()
        if wanted:
            visible = Task.objects.visible_to(self.wiki.user).select_related("status")
            self._tasks |= dict.fromkeys(wanted) | visible.in_bulk(wanted)

    # Pieces

    def link(self, found):
        page = self._pages[found.key]
        if page:
            address = self.wiki.page_address(page)
            return format_html('<a data-testid="wiki-link" href="{}">{}</a>', address, found.shown)
        if not self.wiki.may_write:
            return format_html(
                '<span class="missing" data-testid="missing-link" title="{}">{}</span>',
                say("This page doesn't exist yet."),
                found.shown,
            )
        return format_html(
            '<a class="missing" data-testid="missing-link" href="{}" title="{}">{}</a>',
            self.wiki.new_address(found.title),
            say("This page doesn't exist yet. Make it"),
            found.shown,
        )

    def put(self, found, small):
        page = self._pages[found.key]
        if small:
            return self.link(found)
        if not page:
            return format_html("<p>{}</p>", self.link(found))
        if page in self._stack:
            way = [*self._stack[self._stack.index(page) :], page]
            return _message(
                say("“{page}” can't be shown here, because it contains itself: ", page=page)
                + " → ".join(one.title for one in way)
            )
        self._count += 1
        if self._count > MOST_PUT_IN or self._size > MOST_TEXT or len(self._stack) > DEEPEST:
            return _message(
                say("“{page}” isn't shown here: too many pages are put into each other.", page=page)
            )
        page = Page.objects.prefetch_related("files").get(pk=page.pk)
        self.put_in[page.pk] = page
        return format_html(
            '<div class="put-in" data-testid="put-in" title="{}">{}</div>', page, self.page(page)
        )

    def task(self, number):
        """For somebody who can't see the task it looks like one that doesn't exist."""
        task = self._tasks.get(number)
        if not task:
            return f"#{number}"
        text = f"#{number} {task.title}"
        return format_html(
            '<a data-testid="task-link" href="{}" title="{}"{}>{}</a>',
            reverse("task", args=[number]),
            task.status,
            "" if task.is_open else mark_safe(' class="closed-task"'),
            text if task.is_open else format_html("<s>{}</s>", text),
        )

    def heading(self, inline, level):
        """Returns the level on this page and the id. The prefix keeps it apart from the ids that
        the scripts of our pages look for."""
        for child in inline.children:
            if child.type == "task" and (task := self._tasks.get(child.meta["number"])):
                child.meta["shown"] = f"#{task.pk} {task.title}"
        text = plain(inline).strip()
        level = min(level + self.headings_from - 1, 6)
        stem = "h-" + (re.sub(r"\W+", "-", key_of(text)).strip("-") or "part")
        name, count = stem, 1
        while name in self._ids:
            count += 1
            name = f"{stem}-{count}"
        self._ids.add(name)
        self.headings.append({"level": level, "text": text or "–", "id": name})
        return level, name

    @property
    def contents(self):
        """The table of contents, empty for a short page"""
        if len(self.headings) < MANY_HEADINGS:
            return []
        top = min(heading["level"] for heading in self.headings)
        return [heading | {"depth": heading["level"] - top} for heading in self.headings]


def _message(text):
    return format_html('<p class="not-put-in" data-testid="put-in-message">{}</p>', text)


# How markdown-it writes the tokens for which our pages differ from its own way


def _wiki(renderer, tokens, i, options, env):
    found, showing = tokens[i].meta["found"], env["showing"]
    if found.kind == "put_in":
        return showing.put(found, tokens[i].meta.get("small"))
    return showing.link(found)


def _task(renderer, tokens, i, options, env):
    return env["showing"].task(tokens[i].meta["number"])


def _heading_open(renderer, tokens, i, options, env):
    level, name = env["showing"].heading(tokens[i + 1], int(tokens[i].tag[1]))
    tokens[i + 2].tag = f"h{level}"  # its end
    return format_html('<h{} id="{}">', level, name)


def _file(address, env):
    return env["files"].get(fold(address)) or env["files"].get(fold(unquote(address)))


def _file_address(file, env):
    return env["showing"].wiki.address("wiki-file", file.page_id, file.pk)


def _link_open(renderer, tokens, i, options, env):
    address = str(tokens[i].attrs.get("href", ""))
    if file := _file(address, env):
        address = _file_address(file, env)
    title = (
        format_html(' title="{}"', tokens[i].attrs["title"]) if "title" in tokens[i].attrs else ""
    )
    outside = re.match(r"(https?:)?//", address, re.IGNORECASE)
    rel = mark_safe(' rel="noopener noreferrer"') if outside else ""
    return format_html('<a href="{}"{}{}>', address, title, rel)


def _image(renderer, tokens, i, options, env):
    address, words = str(tokens[i].attrs.get("src", "")), plain(tokens[i])
    title = (
        format_html(' title="{}"', tokens[i].attrs["title"]) if "title" in tokens[i].attrs else ""
    )
    if file := _file(address, env):
        address = _file_address(file, env)
        words = words or file.name
        if not file.picture_type:
            return format_html('<a href="{}"{}>{}</a>', address, title, words)
    elif not re.match(r"https?://|/(?!/)", address, re.IGNORECASE):
        name = unquote(address)
        hint = say("There is no file “{name}” here.", name=name)
        return format_html('<span class="missing-file" title="{}">{}</span>', hint, words or name)
    return format_html('<img src="{}" alt="{}"{} loading="lazy">', address, words, title)


def _markdown():
    md = markdown()
    if "wiki" not in md.renderer.rules:
        for name, rule in {
            "wiki": _wiki,
            "task": _task,
            "heading_open": _heading_open,
            "link_open": _link_open,
            "image": _image,
        }.items():
            md.renderer.rules[name] = partial(rule, md.renderer)
    return md
