"""The only way to change the wiki: it knows the rules. Call it inside a transaction, with things
that were read in the same one. The rights are asked before (see access). Refused is the one of
tasks.services."""

from dataclasses import dataclass, field

from django.db import transaction

from tasks.models import Comment, Task
from tasks.services import Refused, correct_description
from workshop.says import say

from .links import note_page
from .merging import merge
from .models import Link, OldName, Page, PageFile, Version
from .text import key_of, links_in, rename_links


class Conflict(Exception):
    """Somebody else has changed the same place since the person opened the page."""


@dataclass
class Saved:
    page: Page
    others: list = field(default_factory=list)  # names of those whose changes were put together
    corrected: int = 0  # in how many other texts links were corrected


def make_page(wiki, values):
    page = Page(project=wiki.project)
    _check_title(page, values["title"])
    page.title, page.key = values["title"], key_of(values["title"])
    page.parent, page.text = values["under"], values["text"]
    OldName.objects.filter(project=wiki.project, key=page.key).delete()
    page.save()
    _keep(page, wiki.user, values["note"])
    return Saved(page)


def save_page(wiki, page, seen, values):
    """seen: the number of the version that the person had when they began to write. What others
    have changed since then stays, if it is somewhere else in the page."""
    result = Saved(page)
    if seen != page.version:
        values, result.others = _together(wiki, page, seen, values)
    _check_title(page, values["title"])
    _check_parent(page, values["under"])
    old_key, renamed = page.key, page.title != values["title"]
    page.title, page.key = values["title"], key_of(values["title"])
    page.parent, page.text = values["under"], values["text"]
    if renamed:
        # Links with the new name are right already, except when only its capitals change.
        names = {old_key, *page.old_names.values_list("key", flat=True)} - ({page.key} - {old_key})
        titles = dict.fromkeys(names, page.title)
        page.text = rename_links(page.text, titles)
        OldName.objects.filter(project=page.project, key=page.key).delete()
        if page.key != old_key:
            page.old_names.create(project=page.project, key=old_key)
    page.save()
    _keep(page, wiki.user, values["note"])
    if renamed:
        result.corrected = _correct_links(page, wiki.user, titles)
    return result


def _keep(page, user, note):
    page.version += 1
    page.save(update_fields=["version"])
    page.versions.create(
        number=page.version,
        title=page.title,
        parent=page.parent,
        text=page.text,
        note=note,
        user=user,
    )
    note_page(page)


def _check_title(page, title):
    there = Page.objects.filter(project=page.project, key=key_of(title)).exclude(pk=page.pk)
    if other := there.first():
        raise Refused(("title", say("There is already a page “{other}”.", other=other)))


def _check_parent(page, parent):
    above = parent
    while above:
        if above == page:
            raise Refused(
                ("under", say("A page can't lie under itself or under a page that is under it."))
            )
        above = above.parent


# When somebody else has saved meanwhile


def _together(wiki, page, seen, values):
    """The values with the changes of the others, and the names of the others."""
    base = page.versions.filter(number=seen).first() or Version(number=0)
    title = _one_of(base.title, values["title"], page.title)
    parent = _one_of(base.parent, values["under"], page.parent)
    # A page that was renamed meanwhile has changed the links in the text by itself.
    present = [_with_present_titles(wiki, text) for text in (base.text, values["text"], page.text)]
    text = merge(*present)
    if text is None:
        raise Conflict
    others = page.versions.filter(number__gt=base.number).exclude(user=wiki.user)
    names = list(dict.fromkeys(others.values_list("user__name", flat=True)))
    return values | {"title": title, "under": parent, "text": text}, names


def _one_of(base, mine, theirs):
    if theirs == base or theirs == mine:
        return mine
    if mine == base:
        return theirs
    raise Conflict


def _with_present_titles(wiki, text):
    pages = wiki.find(links_in(text))
    return rename_links(text, {key: page.title for key, page in pages.items() if page.key != key})


# When a page gets another name


def _correct_links(page, user, titles):
    """In all other pages of the wiki, and in the tasks and comments of the project."""
    links = Link.objects.filter(project=page.project, key__in=list(titles))
    note = say("Links corrected, because a page is called “{page}” now", page=page)
    pages = Page.objects.filter(pk__in=links.exclude(page=page).values("page"))
    tasks = Task.objects.filter(pk__in=links.values("task"))
    comments = Comment.objects.filter(pk__in=links.values("comment")).select_related(
        "task__project"
    )
    # Read before anything is written: that changes the links.
    pages, tasks = list(pages), list(tasks.select_related("project", "status", "stretch"))
    comments = list(comments)
    for other in pages:
        other.text = rename_links(other.text, titles)
        other.save(update_fields=["text"])
        _keep(other, user, note)
    for task in tasks:
        correct_description(task, user, rename_links(task.description, titles, put_in=False))
    for comment in comments:
        comment.text = rename_links(comment.text, titles, put_in=False)
        comment.save(update_fields=["text"])
    return len(pages) + len(tasks) + len(comments)


# Old versions, protecting, deleting


def bring_back(wiki, page, version):
    """The text of an old version. Its name and its place in the tree stay as they are now."""
    page.text = version.text
    page.save(update_fields=["text"])
    _keep(page, wiki.user, say("Version {number} brought back", number=version.number))


def set_protected(page, protected):
    page.protected = protected
    page.save(update_fields=["protected"])


def delete_page(page):
    """With its versions and files. Links to it lead to a page that doesn't exist any more."""
    under = sorted(page.children.values_list("title", flat=True), key=key_of)
    if under:
        names = ", ".join(f"“{title}”" for title in under[:5]) + (" …" if len(under) > 5 else "")
        raise Refused(
            (
                None,
                say(
                    "“{page}” can't be deleted, because there are pages under it: {names}. Delete them first, or put them under another page.",
                    page=page,
                    names=names,
                ),
            )
        )
    files = [one.file for one in page.files.all()]
    page.delete()
    transaction.on_commit(lambda: [file.delete(save=False) for file in files])


# Files


def add_file(page, user, new):
    """new: a documents.reading.NewFile"""
    if any(key_of(one.name) == key_of(new.name) for one in page.files.all()):
        raise Refused(
            (
                "file",
                say(
                    "There is already a file “{name}” on this page. Remove it first, or give the new one another name.",
                    name=new.name,
                ),
            )
        )
    new.version = PageFile(
        page=page,
        file=new.upload,
        name=new.name,
        size=new.size,
        picture_type=new.picture_type,
        added_by=user,
    )
    new.version.save()


def remove_file(file):
    content = file.file
    file.delete()
    transaction.on_commit(lambda: content.delete(save=False))
