"""How many of the reports of a project were answered and solved in time, by month"""

from dataclasses import dataclass, field

from django.db.models import Prefetch
from django.utils import timezone

from clients.models import Report
from tasks.models import Stay

from .clock import WorkingTime, clocks_of, limits


@dataclass
class Month:
    name: str  # like 2027-05
    reports: int = 0
    # What is certain: True or False for each report
    answered: list = field(default_factory=list)
    solved: list = field(default_factory=list)

    @property
    def answered_text(self):
        return percent(self.answered)

    @property
    def solved_text(self):
        return percent(self.solved)


def percent(kept):
    """100 % only when it is really all of them, and 0 % only when it is none"""
    if not kept:
        return "–"
    share = 100 * sum(kept) / len(kept)
    return f"{round(share) if share in (0, 100) else min(max(round(share), 1), 99)} %"


def months_of(project):
    """The newest first. A report belongs to the month in which it came. One that is still running
    counts as soon as its time is over, because then it can't be kept any more."""
    stays = Prefetch("task__stays", Stay.objects.select_related("status"))
    reports = Report.objects.filter(task__project=project).select_related("task__status")
    now, times, working, months = timezone.now(), limits(), WorkingTime(), {}
    for report in reports.prefetch_related(stays):
        name = f"{timezone.localdate(report.at):%Y-%m}"
        month = months.setdefault(name, Month(name))
        month.reports += 1
        clocks = clocks_of(report, now, times, working)
        for found, kept, clock in (
            (month.answered, report.answer_kept, clocks[0]),
            (month.solved, report.solution_kept, clocks[1]),
        ):
            if kept is not None:
                found.append(kept)
            elif clock and clock.too_late:
                found.append(False)
    return sorted(months.values(), key=lambda month: month.name, reverse=True)
