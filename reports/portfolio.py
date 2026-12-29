"""The page of the board: how all projects stand"""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Count, Sum

from clients.models import Acceptance
from projects.tree import as_tree
from workshop.amounts import divide

from .figures import next_milestones, progress_of
from .models import ASPECTS, Colour, Report, trend

NOTHING = (-1, 0)  # no report is less urgent than a green one


@dataclass
class Row:
    project: object
    depth: int
    progress: int
    milestone: object  # or None
    report: Report | None  # the last one that was published
    colours: list = field(default_factory=list)  # [(aspect, colour, trend or "")]
    stars: str = "–"  # what clients have given on average, like 4.5
    worst_place: int = 0  # its place when the worst come first

    @property
    def badness(self):
        """What is red counts more than anything that is yellow."""
        if not self.report:
            return NOTHING
        colours = [colour for _, colour in self.report.colours]
        return colours.count(Colour.RED), colours.count(Colour.YELLOW)


def last_two(projects):
    """{number of the project: its last published reports, the newest first}"""
    found = defaultdict(list)
    reports = Report.objects.filter(project__in=projects, published_at__isnull=False)
    for number, project in reports.order_by("-published_at", "-pk").values_list("pk", "project"):
        if len(found[project]) < 2:
            found[project].append(number)
    reports = reports.in_bulk([number for numbers in found.values() for number in numbers])
    return {project: [reports[pk] for pk in numbers] for project, numbers in found.items()}


def stars_of(projects):
    """{number of the project: the average of all stars that its clients have given}"""
    rated = Acceptance.objects.filter(project__in=projects, stars__isnull=False).order_by()
    rows = rated.values_list("project").annotate(sum=Sum("stars"), count=Count("pk"))
    return {project: show_tenths(total, count) for project, total, count in rows}


def show_tenths(total, count):
    """A half goes up, as everywhere"""
    tenths = divide(10 * total, count)
    return f"{tenths // 10}.{tenths % 10}"


def rows_of(projects):
    """In the order of the page “Projects”"""
    projects = list(projects)
    progress, milestones = progress_of(projects), next_milestones(projects)
    reports, stars, rows = last_two(projects), stars_of(projects), []
    for depth, project in as_tree(projects):
        now, before = (*reports.get(project.pk, ()), None, None)[:2]
        row = Row(project, depth, progress[project.pk], milestones.get(project.pk), now)
        row.stars = stars.get(project.pk, row.stars)
        for aspect in ASPECTS if now else ():
            colour = getattr(now, aspect)
            change = trend(getattr(before, aspect), colour) if before else ""
            row.colours.append((aspect, colour, change))
        rows.append(row)
    for place, row in enumerate(_worst_first(rows)):
        row.worst_place = place
    return rows


def _worst_first(rows):
    """Also then the projects inside others stand under them. So a project comes as early as the worst
    of those inside it, otherwise that one would be hidden far below."""
    blocks = []  # [the row, those inside it]
    for row in rows:
        if blocks and row.depth > blocks[0][0].depth:
            blocks[-1][1].append(row)
        else:
            blocks.append((row, []))
    blocks.sort(
        key=lambda block: (max(one.badness for one in (block[0], *block[1])), block[0].badness),
        reverse=True,
    )
    return [one for row, within in blocks for one in (row, *_worst_first(within))]
