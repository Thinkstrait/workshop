"""Counting holidays. Everything is counted in half days, so that sums stay whole numbers. The
days that count are Monday to Friday without the holidays of everybody, whatever a project does."""

from dataclasses import dataclass
from datetime import date

from django.utils import timezone

from projects.workdays import weekdays

from .models import Absence, State, Why


def halves_of(absence, first, last, workdays):
    """How many half days of it lie between these two days, both included"""
    begin, end = max(absence.first, first), min(absence.last, last)
    return absence.halves * workdays.count(begin, end) if begin <= end else 0


def shown(halves):
    """9 as 4.5"""
    sign, halves = "-" if halves < 0 else "", abs(halves)
    return f"{sign}{halves // 2}{'.5' if halves % 2 else ''}"


@dataclass
class Year:
    """The holidays of a person in one year. What is approved and has begun is taken; everything
    else that wasn't refused is planned, also when it still has to be approved."""

    number: int
    whole: int
    taken_halves: int = 0
    planned_halves: int = 0

    @property
    def left_halves(self):
        return self.whole - self.taken_halves - self.planned_halves

    @property
    def taken(self):
        return shown(self.taken_halves)

    @property
    def planned(self):
        return shown(self.planned_halves)

    @property
    def left(self):
        return shown(self.left_halves)


def years_of(people, numbers, without=None):
    """{(number of the person, year): Year}. people: a list; without: an Absence that doesn't count"""
    workdays, today = weekdays(), timezone.localdate()
    years = {(one.pk, n): Year(n, int(one.holidays * 2)) for one in people for n in numbers}
    holidays = Absence.objects.filter(why=Why.HOLIDAY, user__in=people)
    for absence in holidays.exclude(state=State.REFUSED).exclude(pk=without and without.pk):
        for n in numbers:
            year, end = years[absence.user_id, n], date(n, 12, 31)
            whole = halves_of(absence, date(n, 1, 1), end, workdays)
            taken = 0
            if absence.state == State.APPROVED:
                taken = halves_of(absence, date(n, 1, 1), min(end, today), workdays)
            year.taken_halves += taken
            year.planned_halves += whole - taken
    return years


def year_of(person, number):
    return years_of([person], [number])[person.pk, number]
