"""Which folders and documents somebody sees. Every page and every list asks here.

The project itself is judged by projects.access. Here comes what holds inside it:
- A folder can be only for managers, with everything in it at any depth.
- What is in the bin, or in a folder that is, isn't there; only the page of the bin shows it.
- Whoever can't work in the project sees released versions and nothing else. A document without
  one doesn't exist for them."""

from django.db.models import Exists, OuterRef, Q, Subquery
from django.http import Http404

from projects.access import open_project, rights_in, visible_projects
from workshop.search import fold

from .models import Document, State, Version


class Tree:
    """All folders of a project, also those in the bin. Each gets:
    .path   the folders from the top down to it, with itself
    .gone   whether it or one above it is in the bin
    .limited  whether it or one above it is only for managers"""

    def __init__(self, project):
        self.folders = {folder.pk: folder for folder in project.folders.all()}
        self.children = {}
        for folder in self.folders.values():
            self.children.setdefault(folder.parent_id, []).append(folder)
        waiting = [(folder, None) for folder in self.children.get(None, [])]
        while waiting:
            folder, above = waiting.pop()
            folder.path = [*(above.path if above else []), folder]
            folder.gone = folder.deleted_at is not None or bool(above and above.gone)
            folder.limited = folder.managers_only or bool(above and above.limited)
            folder.way = " / ".join(one.name for one in folder.path)
            waiting += [(child, folder) for child in self.children.get(folder.pk, [])]

    def inside(self, folder, also_deleted=False):
        """The folder and all in it. What was thrown away on its own isn't in it any more."""
        found = [folder]
        for one in found:  # grows meanwhile
            found += [
                child
                for child in self.children.get(one.pk, [])
                if also_deleted or child.deleted_at is None
            ]
        return found


class Shelf:
    """The folders and documents of a project as one person sees them."""

    def __init__(self, user, project, rights=None):
        self.user, self.project = user, project
        self.rights = rights or rights_in(user, project)
        self.tree = Tree(project)
        seen = [
            folder
            for folder in self.tree.folders.values()
            if not folder.gone and (self.rights.reads_all or not folder.limited)
        ]
        seen.sort(key=lambda folder: [(fold(one.name), one.pk) for one in folder.path])
        self.folders = {folder.pk: folder for folder in seen}  # in the order of a tree

    def folder(self, pk):
        """None for the top. A folder that the person can't see looks like one that isn't there."""
        if pk is None:
            return None
        if pk not in self.folders:
            raise Http404
        return self.folders[pk]

    def folders_in(self, folder):
        above = folder and folder.pk
        return [one for one in self.folders.values() if one.parent_id == above]

    def versions(self):
        """Of all documents, those that the person may see. The newest first."""
        if self.rights.reads_work:
            return Version.objects.all()
        return Version.objects.filter(state=State.RELEASED)

    def documents(self):
        """A query. shown_pk is the newest version that the person may see, valid_pk the newest
        released one."""
        found = Document.objects.filter(
            Q(folder=None) | Q(folder__in=list(self.folders)), project=self.project, deleted_at=None
        )
        if not self.rights.reads_all:
            found = found.filter(managers_only=False)
        own = self.versions().filter(document=OuterRef("pk"))
        valid = Version.objects.filter(document=OuterRef("pk"), state=State.RELEASED)
        return found.filter(Exists(own)).annotate(
            shown_pk=Subquery(own.values("pk")[:1]), valid_pk=Subquery(valid.values("pk")[:1])
        )

    def rows(self, documents):
        """With everything that a list shows: .shown and .valid are versions, .way is the folder,
        .limited whether only managers see it."""
        rows = list(documents.select_related("reserved_by", "project"))
        numbers = {pk for row in rows for pk in (row.shown_pk, row.valid_pk) if pk}
        mine = Version.objects.filter(document__project=self.project)
        # A query with a limited number of them; together there can be any number.
        numbers = sorted(numbers)
        versions = {}
        for i in range(0, len(numbers), 5000):
            part = mine.filter(pk__in=numbers[i : i + 5000]).select_related("uploaded_by")
            versions |= {version.pk: version for version in part}
        for row in rows:
            row.shown, row.valid = versions[row.shown_pk], versions.get(row.valid_pk)
            folder = self.folders[row.folder_id] if row.folder_id else None
            row.way = folder.way if folder else ""
            row.limited = row.managers_only or bool(folder and folder.limited)
        return sorted(rows, key=lambda row: (fold(row.title), row.pk))


def open_shelf(user, key):
    project, rights = open_project(user, key)
    return Shelf(user, project, rights)


def open_document(user, number):
    """The document like in Shelf.rows, and the shelf. Hidden is the same as not there."""
    document = Document.objects.filter(pk=number, project__in=visible_projects(user))
    document = document.select_related("project").first()
    if document is None:
        raise Http404
    shelf = Shelf(user, document.project)
    rows = shelf.rows(shelf.documents().filter(pk=number))
    if not rows:
        raise Http404
    return rows[0], shelf


def documents_of(task, user):
    """What is linked to the task, as far as this person sees it. It can be in other projects."""
    projects = visible_projects(user).filter(documents__tasks=task).distinct()
    rows = []
    for project in projects:
        shelf = Shelf(user, project)
        rows += shelf.rows(shelf.documents().filter(tasks=task))
    return rows
