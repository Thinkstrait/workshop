"""Entering, removing and judging absences. Call inside a transaction; a Refused must undo it."""

from datetime import date

from projects.workdays import weekdays
from tasks.services import Refused
from workshop.says import say, word

from .days import halves_of, shown, years_of
from .models import Absence, State, Why


def enter(user, first, last, why, half):
    absence = Absence(user=user, first=first, last=last, why=why, half=half)
    _check_free(absence)
    absence.state = State.COUNTS
    if why == Why.HOLIDAY:
        absence.state = State.WAITING
        _check_left(absence)
    absence.save()
    return absence


def judge(user, absence, approved):
    """The caller has made sure that this user can do it."""
    if absence.state != State.WAITING:
        raise Refused((None, say("This holiday is {state} already.", state=word(absence.state))))
    if approved:
        _check_left(absence)
    absence.state = State.APPROVED if approved else State.REFUSED
    absence.judge = user
    absence.save()


def _check_free(absence):
    """Nobody is away for more than the whole day, so only two halves can be on the same day."""
    others = absence.user.absences.exclude(state=State.REFUSED)
    there = list(others.between(absence.first, absence.last))
    for day in {absence.first, *(one.first for one in there if one.first >= absence.first)}:
        on_day = [one for one in there if one.first <= day <= one.last]
        if on_day and absence.halves + sum(one.halves for one in on_day) > 2:
            raise Refused(
                (
                    "first",
                    say(
                        "On {day} you have entered “{why}” already ({days_text}). Remove that first.",
                        day=day,
                        why=word(on_day[0].why),
                        days_text=on_day[0].days_text,
                    ),
                )
            )


def _check_left(absence):
    """A holiday over the end of the year takes from both years."""
    workdays, who = weekdays(), absence.user
    numbers = range(absence.first.year, absence.last.year + 1)
    for (_, number), year in years_of([who], numbers, without=absence).items():
        needed = halves_of(absence, date(number, 1, 1), date(number, 12, 31), workdays)
        left = max(year.left_halves, 0)
        if needed > left:
            raise Refused(
                (
                    "last",
                    say(
                        "This takes {needed} days of holiday in {number}, and there are only {left} left.",
                        needed=shown(needed),
                        number=number,
                        left=shown(left),
                    ),
                )
            )
