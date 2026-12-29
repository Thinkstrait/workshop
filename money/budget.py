"""The budget of a project beside what is used of it, and beside what it will cost in the end."""

from dataclasses import dataclass

from django.db.models import Sum

from projects.access import managed_projects
from projects.models import Project
from projects.tree import inside
from workshop.amounts import divide, show_money

from .costs import Spent
from .models import BudgetLine, Kind

NEARLY, FULL = 80, 100  # percent
ALL = "all"


@dataclass
class KindRow:
    kind: str
    budget_cents: int
    used_cents: int
    planned: bool  # whether there is any budget at all, for whatever kind

    @property
    def budget(self):
        return show_money(self.budget_cents)

    @property
    def used(self):
        return show_money(self.used_cents)

    @property
    def left(self):
        return show_money(self.budget_cents - self.used_cents)

    def _reaches(self, percent):
        return self.used_cents * 100 >= self.budget_cents * percent

    @property
    def over(self):
        return self.planned and self.used_cents > 0 and self._reaches(FULL)

    @property
    def warning(self):
        return self.planned and self.used_cents > 0 and self._reaches(NEARLY) and not self.over

    @property
    def percent(self):
        """In whole numbers, but never rounded up to one from which the row is marked."""
        if not self.budget_cents:
            return "–" if self.used_cents else "0 %"
        percent = divide(self.used_cents * 100, self.budget_cents)
        for limit in (NEARLY, FULL):
            if percent == limit and not self._reaches(limit):
                percent -= 1
        return f"{percent} %"


class Overview:
    def __init__(self, projects):
        numbers = [project.pk for project in projects]
        spent = Spent(numbers)
        lines = BudgetLine.objects.filter(project__in=numbers).order_by()
        budget = dict(lines.values_list("kind").annotate(Sum("cents")))
        whole = sum(budget.values())
        self.rows = [
            KindRow(kind, budget.get(kind, 0), spent.of_kind(kind), whole > 0)
            for kind in Kind.values
        ]
        self.rows.append(KindRow(ALL, whole, spent.total(), whole > 0))
        to_come = spent.still_to_come()
        forecast = spent.total() + to_come
        self.budget_cents, self.forecast_cents = whole, forecast
        self.budget, self.used = show_money(whole), show_money(spent.total())
        self.to_come, self.forecast = show_money(to_come), show_money(forecast)
        self.difference = show_money(abs(whole - forecast))
        self.too_much = whole > 0 and forecast > whole
        self.planned = whole > 0
        self.no_rate = spent.names_without_rate()


def projects_inside(project, user):
    """Those that the person manages, and how many others there are: their costs aren't shown."""
    within = inside(project, Project.objects.filter(is_template=False))
    managed = set(managed_projects(user).values_list("pk", flat=True))
    seen = [p for p in within if p.pk in managed]
    return seen, len(within) - len(seen)
