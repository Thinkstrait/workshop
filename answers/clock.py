"""How long a report has waited for its first answer, and for its solution. Only working hours count:
Monday to Friday from 8 to 17, without holidays. While the task has a waiting status, or is closed,
the clock for the solution stands still. The one for the answer runs until we write something for the
client, or finish the task."""

from dataclasses import dataclass
from datetime import timedelta

from django.utils import timezone

from projects.workdays import weekdays

from .models import AnswerTime

BEGIN = timedelta(hours=8)
DAY = timedelta(hours=9)


class WorkingTime:
    def __init__(self):
        self.days = weekdays()

    def _until(self, moment):
        """All working time from the beginning of the calendar until then"""
        local = timezone.localtime(moment)
        day = local.date()
        number = self.days.number(day)
        if not self.days.works(day):
            return number * DAY
        clock = timedelta(hours=local.hour, minutes=local.minute, seconds=local.second)
        return (number - 1) * DAY + min(max(clock - BEGIN, timedelta(0)), DAY)

    def between(self, begin, end):
        return max(self._until(end) - self._until(begin), timedelta(0))


def solution_time(report, now, working=None):
    """The working time during which it was up to us, until now"""
    working = working or WorkingTime()
    stays = [stay for stay in report.task.stays.all()]  # can be fetched beforehand, with .status
    used = timedelta(0)
    for stay, following in zip(stays, [*stays[1:], None], strict=True):
        begin = max(stay.begin, report.at)
        end = following.begin if following else now
        if end > begin and not stay.status.closed and not stay.status.waiting:
            used += working.between(begin, end)
    return used


def limits():
    """{priority: (for the answer, for the solution)}, each a time or None"""

    def time(hours):
        return None if hours is None else timedelta(seconds=round(hours * 3600))

    return {
        one.priority: (time(one.first_answer), time(one.solution))
        for one in AnswerTime.objects.all()
    }


@dataclass
class Clock:
    limit: timedelta
    used: timedelta

    @property
    def left(self):
        return self.limit - self.used

    @property
    def too_late(self):
        return self.left <= timedelta(0)

    @property
    def hurry(self):
        return not self.too_late and self.left * 4 < self.limit

    @property
    def text(self):
        """In hours, with one decimal; less than 0 when it is over"""
        text = f"{self.left / timedelta(hours=1):.1f}"
        return "0.0" if text == "-0.0" else text


def clocks_of(report, now=None, times=None, working=None):
    """(for the answer, for the solution): a Clock each, or None if it is over or nothing is set"""
    now, working = now or timezone.now(), working or WorkingTime()
    answer, solution = (times or limits()).get(report.task.priority, (None, None))
    closed = report.task.status.closed
    first = second = None
    if answer is not None and not report.answered_at and not closed:
        first = Clock(answer, working.between(report.at, now))
    if solution is not None and not closed:
        second = Clock(solution, solution_time(report, now, working))
    return first, second


def _kept(limit, used):
    return None if limit is None else used <= limit


def note_answer(report, now):
    """The client has got the first answer: whether it was in time is certain from now on."""
    if report.answered_at:
        return
    limit = limits().get(report.task.priority, (None, None))[0]
    report.answered_at = now
    report.answer_kept = _kept(limit, WorkingTime().between(report.at, now))
    report.save(update_fields=["answered_at", "answer_kept"])


def note_status(report, now):
    """The task has got another status just now."""
    status = report.task.status
    solved = status.finished
    if solved and report.solved_at:
        return
    if solved:
        note_answer(report, now)
        limit = limits().get(report.task.priority, (None, None))[1]
        report.solution_kept = _kept(limit, solution_time(report, now))
        report.solved_at = now
    else:
        report.solved_at = report.solution_kept = None
    report.save(update_fields=["solved_at", "solution_kept"])
