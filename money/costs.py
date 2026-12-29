"""What things cost: the hours of people, and everything else, so far and in the end."""

from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from operator import itemgetter

from django.utils import timezone

from hours.amounts import in_minutes
from hours.models import Entry
from people.models import User
from projects.models import WORKING_ROLES, Member
from tasks.models import Task
from workshop.amounts import divide, show_money

from .models import Cost, Kind, Rate


class Rates:
    """All rates, read once"""

    def __init__(self):
        self._found = defaultdict(list)  # {(person, project or None): [(valid from, cents)]}
        rates = Rate.objects.order_by("valid_from")
        for user, project, day, cents in rates.values_list(
            "user", "project", "valid_from", "cents"
        ):
            self._found[user, project].append((day, cents))

    def at(self, user, project, day):
        """Of the person in the project on this day, in cents. The one for the project goes before
        the general one. None if there is no rate that is valid then. All by their numbers."""
        for key in ((user, project), (user, None)):
            rates = self._found.get(key, ())
            if place := bisect_right(rates, day, key=itemgetter(0)):
                return rates[place - 1][1]
        return None


@dataclass
class CostOfHours:
    cents: int
    known: bool  # False: there is no rate, so it counts as nothing

    @property
    def text(self):
        return show_money(self.cents)


def _cost(rates, user, project, day, minutes, billed):
    """billed: what it was when it came on an invoice, otherwise None. Then no rate matters."""
    if billed is not None:
        return CostOfHours(billed, True)
    rate = rates.at(user, project, day)
    return CostOfHours(divide(minutes * (rate or 0), 60), rate is not None)


def cost_of(entry, project, rates):
    billed = entry.billed.cents if hasattr(entry, "billed") else None
    return _cost(rates, entry.user_id, project, entry.day, entry.minutes, billed)


class Spent:
    """What some projects have cost so far, and what they will cost in the end."""

    def __init__(self, projects):
        """projects: a list, or their numbers"""
        self.projects = [getattr(project, "pk", project) for project in projects]
        self.rates = Rates()
        self.sums = Counter()  # {(project, kind): cents}
        self.no_rate = set()  # the numbers of people whose hours count as nothing
        self._minutes = Counter()  # {task: minutes}
        entries = Entry.objects.filter(task__project__in=self.projects).order_by()
        for project, task, user, day, minutes, billed in entries.values_list(
            "task__project", "task", "user", "day", "minutes", "billed__cents"
        ):
            cost = _cost(self.rates, user, project, day, minutes, billed)
            self.sums[project, Kind.WORK.value] += cost.cents
            self._minutes[task] += minutes
            if not cost.known:
                self.no_rate.add(user)
        for cost in Cost.objects.filter(project__in=self.projects):
            self.sums[cost.project_id, cost.kind] += cost.cents

    def of_kind(self, kind):
        return sum(self.sums[project, kind] for project in self.projects)

    def of_project(self, project):
        return sum(self.sums[project.pk, kind] for kind in Kind.values)

    def total(self):
        return sum(self.sums.values())

    def still_to_come(self):
        """The hours left of the open tasks, with the rates of today. A task with subtasks has no
        hours left of its own, because its estimate is that of its subtasks."""
        today, total = timezone.localdate(), 0
        team = self._team_rates(today)
        tasks = Task.objects.open().filter(project__in=self.projects, subtasks=None)
        for pk, project, person, estimate in tasks.exclude(estimate=None).values_list(
            "pk", "project", "assignee", "estimate"
        ):
            left = in_minutes(estimate) - self._minutes[pk]
            if left <= 0:
                continue
            rates = team[project]
            if person:
                rate = self.rates.at(person, project, today)
                rates = [] if rate is None else [rate]
                if rate is None:
                    self.no_rate.add(person)
            if rates:
                total += divide(left * sum(rates), 60 * len(rates))
        return total

    def _team_rates(self, today):
        """{project: the rates of its managers and workers who have one}"""
        team = defaultdict(list)
        members = Member.objects.filter(project__in=self.projects, role__in=WORKING_ROLES)
        for project, user in members.order_by().values_list("project", "user"):
            rate = self.rates.at(user, project, today)
            if rate is not None:
                team[project].append(rate)
        return team

    def names_without_rate(self):
        return list(User.objects.filter(pk__in=self.no_rate).values_list("name", flat=True))
