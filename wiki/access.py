"""Whose wiki it is, and what a person can do in it. The project itself is judged by
projects.access: whoever sees it reads its wiki."""

from dataclasses import dataclass
from urllib.parse import urlencode

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404
from django.urls import reverse

from people.models import User
from projects.access import Rights, open_project, reported_projects
from projects.models import Project
from workshop.says import say

from .models import OldName, Page
from .text import key_of


@dataclass(frozen=True)
class Wiki:
    """The wiki of a project, or of the firm, for one person."""

    user: User
    project: Project | None  # None: the one of the firm
    rights: Rights | None

    @property
    def may_write(self):
        return self.rights.work if self.project else True

    @property
    def may_manage(self):
        """Protecting and deleting pages, and changing protected ones"""
        return self.rights.manage if self.project else self.user.is_admin

    def may_change(self, page):
        return self.may_manage if page.protected else self.may_write

    def require_write(self):
        if self.project:
            self.rights.require_work()

    def require_change(self, page):
        self.require_write()
        if not self.may_change(page):
            raise PermissionDenied(self.why_protected(page))

    def why_protected(self, page):
        who = say("a manager of this project") if self.project else say("the administrator")
        return say("“{page}” is protected. Only {who} can change it.", page=page, who=who)

    def require_manage(self):
        if self.project:
            self.rights.require_open()
        if not self.may_manage:
            raise PermissionDenied(
                say("Only a manager of this project can do that.")
                if self.project
                else say("Only the administrator can do that in the wiki of the firm.")
            )

    def pages(self):
        return Page.objects.filter(project=self.project)

    def page(self, pk):
        page = self.pages().select_related("parent").filter(pk=pk).first()
        if page is None:
            raise Http404
        return page

    def find(self, keys):
        """{key: page} for those that exist, also by their old names. The pages have only their
        titles."""
        keys = list(keys)
        old = OldName.objects.filter(project=self.project, key__in=keys)
        found = {name.key: name.page for name in old.select_related("page").defer("page__text")}
        return found | {page.key: page for page in self.pages().filter(key__in=keys).defer("text")}

    def named(self, title):
        return self.find([key_of(title)]).get(key_of(title))

    # Addresses

    def address(self, name, *args):
        return reverse(name, args=[*([self.project.key] if self.project else []), *args])

    def page_address(self, page):
        return self.address("wiki-page", page.title)

    def new_address(self, title="", under=""):
        entries = {name: value for name, value in (("title", title), ("under", under)) if value}
        return self.address("new-page") + (f"?{urlencode(entries)}" if entries else "")


def open_wiki(user, key=None):
    if key is None:
        return Wiki(user, None, None)
    return Wiki(user, *open_project(user, key))


def visible_pages(user):
    """In all wikis, except those of templates"""
    return Page.objects.filter(Q(project=None) | Q(project__in=reported_projects(user)))
