"""Making a project from another one, and putting a template into a project. Call it inside a
transaction. Everything new is made by the parts that know it: tasks.copies, wiki.services ..."""

from collections import defaultdict
from dataclasses import dataclass

from django.core.files.base import ContentFile

from boards.models import Board, Column
from custom.models import Field
from documents.access import Tree
from documents.models import Folder
from inbox.models import Reason
from inbox.tell import NewMembers, Teller
from projects.access import rights_in
from projects.models import Membership, Project, TeamRole
from tasks.copies import Days, checked, earliest_of, in_order, make_copies, tasks_of
from tasks.models import CheckPoint, Milestone, Task, Value
from tasks.services import Refused, _check_moved_whole, _check_types, names_of
from wiki.access import Wiki
from wiki.models import Page
from wiki.services import make_page, set_protected
from wiki.text import LONGEST
from workshop.says import listed, say

from .words import put_in, words_in

MANY = 5  # more tasks than this are not listed by name


@dataclass(frozen=True)
class Parts:
    """What is taken over"""

    tasks: bool = True
    milestones: bool = True
    boards: bool = True
    members: bool = True
    folders: bool = True
    pages: bool = True


ONLY_TASKS = Parts(milestones=False, boards=False, members=False, folders=False, pages=False)


def _folders_of(project):
    """Without what is in the bin, each one after the one around it"""
    folders = [folder for folder in Tree(project).folders.values() if not folder.gone]
    return sorted(folders, key=lambda folder: (len(folder.path), folder.pk))


def _pages_of(project):
    """Each one after the one above it"""
    children = defaultdict(list)
    for page in Page.objects.filter(project=project).order_by("pk"):
        children[page.parent_id].append(page)
    found = children[None]
    for page in found:  # grows meanwhile
        found += children[page.pk]
    return found


def words_of(source, parts, whole=True):
    """All words in curly brackets in what is taken over. whole: also the project itself"""
    texts = [source.description] if whole else []
    if parts.tasks:
        for title, description, client_text in source.tasks.order_by("pk").values_list(
            "title", "description", "client_text"
        ):
            texts += [title, description, client_text]
        points = CheckPoint.objects.filter(task__project=source).order_by("task", "pk")
        texts += points.values_list("text", flat=True)
        values = Value.objects.filter(task__project=source, field__kind="text")
        texts += values.order_by("task", "pk").values_list("raw", flat=True)
    if parts.milestones:
        for name, description in source.milestones.values_list("name", "description"):
            texts += [name, description]
    if parts.boards:
        texts += source.boards.values_list("name", flat=True)
    if parts.folders:
        texts += [folder.name for folder in _folders_of(source)]
    if parts.pages:
        texts += [page.text for page in _pages_of(source)]
    return words_in(texts)


# A whole project


def copy_project(source, user, name, key, first_day, parts, answers, files):
    """answers: {word: what to write instead}. files: a list that gets the files that are written,
    because they don't disappear by themselves if the transaction is undone. What belongs to the old project alone isn't taken
    over: where it lies, the address of its client, and everything that has happened in it."""
    text = put_in(answers)
    project = Project.objects.create(
        key=key,
        name=name,
        description=text(source.description),
        public=source.public,
        works_on=source.works_on,
        surcharge=source.surcharge,
        tax=source.tax,
    )
    project.unused_types.set(source.unused_types.all())
    for own in Field.objects.filter(projects=source):  # those that only some projects have
        own.projects.add(project)
    if parts.members:
        _copy_members(source, project, user)
    tasks = tasks_of(source) if parts.tasks else []
    milestones = list(source.milestones.all()) if parts.milestones else []
    earliest = earliest_of(tasks, [milestone.day for milestone in milestones])
    days = Days(source, project, earliest, first_day)
    made = _copy_milestones(milestones, project, days, text)
    if tasks:
        copies = make_copies(
            tasks, user, project, days.of_task, text=text, milestones=made, keep_places=True
        )
        _tell_given(user, project, copies)
    if parts.boards:
        _copy_boards(source, project, text)
    if parts.folders:
        _copy_folders(source, project, text)
    if parts.pages:
        _copy_pages(source, project, user, text, files)
    return project


def _copy_members(source, project, user):
    new_members = NewMembers(user, [project])
    for one in source.memberships.all():
        Membership.objects.create(project=project, user_id=one.user_id, role=one.role)
    for one in source.team_roles.all():
        TeamRole.objects.create(project=project, team_id=one.team_id, role=one.role)
    new_members.tell()


def _copy_milestones(milestones, project, days, text):
    """All are open. Returns {number of the old one: the new one}"""
    return {
        old.pk: Milestone.objects.create(
            project=project,
            name=checked(text(old.name), 200, say("name of the milestone")),
            day=days.of_day(old.day),
            description=text(old.description),
            for_inside=old.for_inside,
            amount=old.amount,
        )
        for old in milestones
    }


def _copy_boards(source, project, text):
    for old in source.boards.prefetch_related("columns"):
        board = Board.objects.create(
            project=project,
            name=checked(text(old.name), 100, say("name of the board")),
            lanes=old.lanes,
            for_stretch=old.for_stretch,
        )
        Column.objects.bulk_create(
            Column(board=board, status_id=one.status_id, position=one.position, limit=one.limit)
            for one in old.columns.all()
        )


def _copy_folders(source, project, text):
    made, names = {None: None}, set()
    for old in _folders_of(source):
        name = checked(text(old.name), 100, say("name of the folder"))
        if (old.parent_id, name.casefold()) in names:
            raise Refused(
                (None, say("There would be two folders “{name}” in the same place.", name=name))
            )
        names.add((old.parent_id, name.casefold()))
        made[old.pk] = Folder.objects.create(
            project=project,
            parent=made[old.parent_id],
            name=name,
            managers_only=old.managers_only,
        )


def _copy_pages(source, project, user, text, files):
    """As they are now, without their older versions"""
    wiki, made = Wiki(user, project, rights_in(user, project)), {None: None}
    note = f"Taken over from {source}"[:300]
    for old in _pages_of(source):
        values = {
            "title": old.title,
            "under": made[old.parent_id],
            "text": checked(text(old.text), LONGEST, say("text of a page")),
            "note": note,
        }
        page = made[old.pk] = make_page(wiki, values).page
        if old.protected:
            set_protected(page, True)
        for one in old.files.all():
            if new := _copy_file(one, page, user):
                files.append(new.file)


def _copy_file(old, page, user):
    try:
        with old.file.open("rb") as content:
            data = ContentFile(content.read(), name=old.name)
    except FileNotFoundError:  # like downloading it: there is nothing to take over
        return None
    new = type(old)(
        page=page,
        file=data,
        name=old.name,
        size=old.size,
        picture_type=old.picture_type,
        added_by=user,
    )
    new.save()
    return new


# A part


def insert(source, user, project, under, first_day, answers):
    """Puts the tasks of a template into a project, under a task of it or at the top. Returns the
    tasks.copies.Copies."""
    tasks = tasks_of(source)
    if not tasks:
        raise Refused(("source", say("{source} has no tasks that could be put in.", source=source)))
    above = under
    while above:
        if above.status.finished:
            reason = say(
                "{value} is {status}. Open that task again first.",
                value=names_of([above.pk], user),
                status=above.status,
            )
            raise Refused(("under", reason))
        above = above.parent
    _check_types(project, tasks, user)
    days = Days(source, project, earliest_of(tasks), first_day)
    copies = make_copies(tasks, user, project, days.of_task, under=under, text=put_in(answers))
    parts = Task.objects.filter(pk__in=[copy.pk for copy in copies.by_number.values()])
    parts = parts.exclude(start=None, due=None).filter(subtasks=None)
    _check_moved_whole(parts.select_related("milestone", "parent"), user)
    _tell_given(user, project, copies)
    return copies


def _tell_given(user, project, copies):
    """One message for each person, however many tasks they have now"""
    given = defaultdict(list)
    for copy in in_order(copies.by_number.values()):
        if copy.assignee_id:
            given[copy.assignee_id].append(f"{copy.pk} “{copy.title}”")
    if not given:
        return
    teller = Teller(user)
    for person, names in given.items():
        more = [say("{count} more", count=len(names) - MANY)] if len(names) > MANY else []
        lines = [say("New tasks for you: {names}", names=listed(names[:MANY] + more))]
        teller.tell({person: {Reason.GIVEN}}, project=project, lines=lines)
