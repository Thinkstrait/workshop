"""Which texts have links to which pages: of pages, and of the tasks and comments of a project.
A link belongs to a title, so it is found again when a page with that title is made."""

from dataclasses import dataclass

from django.db.models import Q

from tasks.models import Task

from .models import Link, OldName
from .text import links_in


def _note(project, source, links):
    """source: like {"page": page}"""
    there = dict(Link.objects.filter(**source).values_list("key", "title"))
    if links != there:
        Link.objects.filter(**source).delete()
        Link.objects.bulk_create(
            Link(project=project, key=key, title=title, **source) for key, title in links.items()
        )


def note_page(page):
    _note(page.project, {"page": page}, links_in(page.text))


# These two are called whenever a task or a comment was saved, see apps.


def note_task(instance, created, **kwargs):
    links = links_in(instance.description, put_in=False)
    if links or not created:
        _note(instance.project, {"task": instance}, links)


def note_comment(instance, created, **kwargs):
    links = links_in(instance.text, put_in=False)
    if links or not created:
        _note(instance.task.project, {"comment": instance}, links)


def names_of(page):
    """The keys that lead to the page"""
    return [page.key, *page.old_names.values_list("key", flat=True)]


def links_to(page):
    return Link.objects.filter(project=page.project, key__in=names_of(page))


@dataclass
class Here:
    """Where the links stand. In a project everybody who sees the wiki sees also the tasks."""

    pages: list
    tasks: list


def _sources(wiki, page_numbers, task_numbers):
    tasks = Task.objects.visible_to(wiki.user).filter(pk__in=task_numbers)
    return Here(
        sorted(wiki.pages().filter(pk__in=page_numbers).defer("text"), key=lambda page: page.key),
        list(tasks.select_related("status")),
    )


def linked_from(wiki, page):
    links = links_to(page).exclude(page=page)
    rows = links.values_list("page", "task", "comment__task")
    return _sources(
        wiki, {row[0] for row in rows if row[0]}, {row[1] or row[2] for row in rows} - {None}
    )


def unlinked(wiki):
    """The pages to which nothing leads. A link from the page itself doesn't help anybody."""
    names = dict(OldName.objects.filter(project=wiki.project).values_list("key", "page"))
    pages = list(wiki.pages().defer("text"))
    names |= {page.key: page.pk for page in pages}
    linked = {
        names.get(key)
        for key, source in Link.objects.filter(project=wiki.project).values_list("key", "page")
        if names.get(key) != source
    }
    return sorted((page for page in pages if page.pk not in linked), key=lambda page: page.key)


def missing(wiki):
    """[(title, where the links are)] for the pages that don't exist."""
    links = Link.objects.filter(project=wiki.project).order_by("key", "pk")
    links = links.exclude(
        Q(key__in=wiki.pages().values("key"))
        | Q(key__in=OldName.objects.filter(project=wiki.project).values("key"))
    )
    found = {}
    for key, title, page, task, comment_task in links.values_list(
        "key", "title", "page", "task", "comment__task"
    ):
        _, pages, tasks = found.setdefault(key, (title, set(), set()))
        if page:
            pages.add(page)
        else:
            tasks.add(task or comment_task)
    everywhere = _sources(
        wiki,
        {pk for _, pages, _ in found.values() for pk in pages},
        {pk for _, _, tasks in found.values() for pk in tasks},
    )
    return [
        (
            title,
            Here(
                [page for page in everywhere.pages if page.pk in pages],
                [task for task in everywhere.tasks if task.pk in tasks],
            ),
        )
        for title, pages, tasks in found.values()
    ]
