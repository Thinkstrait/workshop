"""What the blocks of a dashboard show. Everything is worked out for the person who looks at it, with
the rights of that person. A block that they may not see is left out completely."""

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlencode

from django.db.models import Count, Q, Sum
from django.utils import timezone

from activity.sources import Scope as ActivityScope
from activity.sources import newest
from custom.models import Status, TaskType
from hours.amounts import show
from hours.report import entries_seen_by
from inbox.summary import monday_of
from money.budget import Overview
from money.models import BudgetLine
from people.models import Team, User, choice_labels
from projects.access import listed_projects, managed_projects, rights_in, visible_projects
from tasks.lists import Scope, TaskList, all_labels
from tasks.milestones import states_of
from tasks.models import Milestone, SavedView, Stretch, Task
from workshop.says import later, say

from .models import Kind

FEW = 10  # rows in a block
WEEKS = 8


@dataclass
class Box:
    block: object
    title: str
    template: str
    context: dict = field(default_factory=dict)
    link: str = ""  # to a page with everything
    note: str = ""


class _Hidden(Exception):
    """The person may not see this block."""


def box_of(block, user):
    """None if it has to be left out"""
    try:
        projects = _projects(block, user)
        return BOXES[block.kind](block, user, projects)
    except _Hidden:
        return None


def _projects(block, user):
    """A query with those that the block is about"""
    if block.project_id is None:
        return listed_projects(user)
    found = visible_projects(user).filter(pk=block.project_id)
    if not found.exists():
        raise _Hidden
    return found


def _tasks_of(projects):
    return Task.objects.filter(project__in=projects)


def _list_address(block, **query):
    address = f"/p/{block.project.key}/tasks" if block.project else "/tasks"
    return f"{address}?{urlencode(query)}" if query else address


# Tasks


def _task_box(block, title, tasks, link):
    found = list(tasks.by_urgency().for_list()[:FEW])
    context = {"tasks": found, "count": tasks.count()}
    return Box(block, title, "dashboards/tasks.html", context, link)


def _my_tasks(block, user, projects):
    tasks = _tasks_of(projects).open().filter(assignee=user)
    link = _list_address(block, status="open", assignee=user.pk) if block.project else "/my-tasks"
    return _task_box(block, say("My tasks"), tasks, link)


def _late_tasks(block, user, projects):
    today = timezone.localdate()
    tasks = _tasks_of(projects).open().filter(due__lt=today)
    query = {"status": "open", "field_1": "due", "is_1": "before", "value_1": today.isoformat()}
    return _task_box(block, say("Late tasks"), tasks, _list_address(block, **query))


def find_view(name, owner, project):
    """The view that its owner means: of their own ones, and of those that are for everybody"""
    views = SavedView.objects.filter(project=project, name__iexact=name)
    views = views.filter(Q(owner=owner) | Q(shared=True))
    return min(views, key=lambda view: (view.owner_id != owner.pk, view.pk), default=None)


def _view(block, user, projects):
    owner = block.dashboard.user
    view = find_view(block.view, owner, block.project)
    if view is None:
        if user != owner:
            raise _Hidden
        note = say("This view doesn't exist any more. Save it again, or remove this block.")
        return Box(block, f"“{block.view}”", "dashboards/note.html", note=note)
    if not view.shared and view.owner_id != user.pk:
        raise _Hidden
    rights = rights_in(user, block.project) if block.project else None
    scope = Scope(user, block.project, rights)
    entries, incomplete = scope.understand(view.entries)
    tasks = TaskList(scope, entries, all_labels())
    if "assignee" in tasks.form.errors:  # nobody whom this person knows
        tasks.rows, tasks.count, tasks.hours = [], 0, 0
    rows = tasks.rows[:FEW]
    tasks.add_own_texts(rows, {column.own for column in tasks.columns} - {None})
    since = Task.objects.filter(pk__in=[row.pk for row in rows]).for_list()
    since = dict(since.values_list("pk", "status_since"))
    for row in rows:
        row.status_since = since.get(row.pk) or timezone.now()
    context = {
        "columns": tasks.columns,
        "rows": [
            (row, [(column, column.shown_text(row)) for column in tasks.columns]) for row in rows
        ],
        "count": tasks.count,
        "hours": tasks.hours_text,
    }
    note = ""
    if incomplete:
        note = say("Something of this view was left out, because you can't see it.")
    elif user == owner and not view.shared:
        note = say(
            "This view is only yours. Others don't see this block when you share the dashboard."
        )
    link = scope.link(entries, view=view.pk)
    return Box(block, f"“{view.name}”", "dashboards/view.html", context, link, note)


# Numbers of tasks


def _count_box(block, title, rows):
    """rows: [(name, number of open tasks, number of all)]"""
    context = {"rows": rows, "most": max((all_ for _, _, all_ in rows), default=1)}
    return Box(block, title, "dashboards/counts.html", context, _list_address(block, status="all"))


def _counts(projects, *fields):
    """{what the tasks have: [open, all]}"""
    found = defaultdict(lambda: [0, 0])
    tasks = _tasks_of(projects).order_by().values_list(*fields, "status__closed")
    for *key, closed, count in tasks.annotate(Count("pk")):
        found[tuple(key)][0] += 0 if closed else count
        found[tuple(key)][1] += count
    return found


def _by_status(block, user, projects):
    counts = _counts(projects, "status")
    rows = [
        (status.name, None, counts[status.pk,][1])
        for status in Status.objects.all()
        if (status.pk,) in counts
    ]
    return _count_box(block, say("Tasks by status"), rows)


def _by_type(block, user, projects):
    counts = _counts(projects, "type")
    rows = [
        (kind.name, *counts[kind.pk,]) for kind in TaskType.objects.all() if (kind.pk,) in counts
    ]
    return _count_box(block, say("Tasks by type"), rows)


def _by_person(block, user, projects):
    counts, teams = _counts(projects, "assignee", "team"), Team.objects.in_bulk()
    rows = [
        (label, *counts[pk, None])
        for pk, label in choice_labels(User.objects.ours()).items()
        if (pk, None) in counts
    ]
    rows += [(str(teams[team]), *numbers) for (_, team), numbers in counts.items() if team]
    if (None, None) in counts:
        rows.append(("nobody", *counts[None, None]))
    return _count_box(block, say("Tasks by person"), rows)


# Hours and money


def _hours(block, user, projects):
    this_week = monday_of(timezone.localdate())
    first = this_week - timedelta(weeks=WEEKS - 1)
    entries = entries_seen_by(user).filter(
        task__project__in=projects, day__gte=first, day__lt=this_week + timedelta(weeks=1)
    )
    sums = Counter()
    for day, minutes in entries.order_by().values_list("day").annotate(Sum("minutes")):
        sums[monday_of(day)] += minutes
    weeks = [first + timedelta(weeks=i) for i in range(WEEKS)]
    context = {
        "weeks": [(monday, sums[monday], show(sums[monday])) for monday in weeks],
        "most": max(sums.values(), default=1),
        "sum": show(sum(sums.values())),
    }
    note = ""
    if user.is_admin:
        pass
    elif managed_projects(user).filter(pk__in=projects.values("pk")).exists():
        note = later("Your own hours, and those of everybody in the projects that you manage.")
    else:
        note = later("Your own hours.")
    return Box(
        block,
        later("Hours of the last {WEEKS} weeks", WEEKS=WEEKS),
        "dashboards/hours.html",
        context,
        "/hours",
        note,
    )


def _budget(block, user, projects):
    """Only for managers. Without a project: all that have a budget"""
    managed = projects.filter(pk__in=managed_projects(user).values("pk"))
    if not managed.exists():
        raise _Hidden
    if block.project_id is None:
        managed = managed.filter(pk__in=BudgetLine.objects.values("project"))
    context = {"rows": [(project, Overview([project])) for project in managed]}
    link = f"/p/{block.project.key}/budget" if block.project else "/money"
    return Box(block, say("Budget"), "dashboards/budget.html", context, link)


# Plans


def _milestones(block, user, projects):
    found = Milestone.objects.filter(project__in=projects, closed_at=None)
    milestones = list(found.select_related("project")[:FEW])
    states = states_of(milestones)
    context = {
        "rows": [(milestone, states[milestone.pk]) for milestone in milestones],
        "count": found.count(),
    }
    link = f"/p/{block.project.key}/roadmap" if block.project else ""
    return Box(block, later("Next milestones"), "dashboards/milestones.html", context, link)


def _stretch(block, user, projects):
    running = Stretch.objects.filter(
        project__in=projects, started_at__isnull=False, finished_at=None
    ).select_related("project")
    rows, today = [], timezone.localdate()
    for stretch in running[:FEW]:
        tasks = list(stretch.tasks.select_related("status"))
        done = [task for task in tasks if task.status.finished]
        rows.append(
            {
                "stretch": stretch,
                "tasks": len(tasks),
                "tasks_done": len(done),
                "points": sum(task.points or 0 for task in tasks),
                "points_done": sum(task.points or 0 for task in done),
                "days_left": (stretch.last - today).days + 1,
            }
        )
    title = say("Running stretch") if block.project else say("Running stretches")
    link = f"/p/{block.project.key}/stretch-board" if block.project and rows else ""
    return Box(block, title, "dashboards/stretch.html", {"rows": rows}, link)


def _activity(block, user, projects):
    scope = ActivityScope(user, projects, whole_firm=block.project_id is None)
    link = f"/p/{block.project.key}/activity" if block.project else "/activity"
    return Box(
        block, say("Last activity"), "dashboards/activity.html", {"rows": newest(scope, FEW)}, link
    )


BOXES = {
    Kind.MY_TASKS: _my_tasks,
    Kind.LATE: _late_tasks,
    Kind.VIEW: _view,
    Kind.BY_STATUS: _by_status,
    Kind.BY_PERSON: _by_person,
    Kind.BY_TYPE: _by_type,
    Kind.HOURS: _hours,
    Kind.BUDGET: _budget,
    Kind.MILESTONES: _milestones,
    Kind.STRETCH: _stretch,
    Kind.ACTIVITY: _activity,
}
