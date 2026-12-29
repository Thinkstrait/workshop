"""On which days things are free, and where a reservation goes when its task moves"""

from datetime import timedelta


def full_day(first, last, taken, how_many):
    """The first of these days on which one more would be too many, or None. taken: the periods of
    the others, as [(first, last)]"""
    starts = [begin for begin, _ in taken if first < begin <= last]
    for day in sorted({first, *starts}):  # only where one begins there can be more than before
        if sum(begin <= day <= end for begin, end in taken) >= how_many:
            return day
    return None


def moved_along(days, old, new, workdays):
    """Where the days of a reservation go when its task goes from the old to the new days; all
    three are pairs. What was reserved for the first or the last day of the task still is. In
    between it goes by days of the calendar if the whole task does, otherwise by working days.
    OverflowError if the calendar ends before."""
    if old[0] != new[0] and old[1] != new[1]:
        by = new[0] - old[0]
        if new[1] - old[1] == by:
            return days[0] + by, days[1] + by
        end = 0
    else:  # the task only got longer or shorter
        end = 0 if old[0] != new[0] else 1
        in_new = new[0] <= days[0] and days[1] <= new[1]
        other_end = days[0] < old[0] if end else days[1] > old[1]  # it belongs to that one
        if in_new or other_end:
            return days
    steps = workdays.number(workdays.on_or_after(new[end])) - workdays.number(
        workdays.on_or_after(old[end])
    )
    first = new[0] if days[0] == old[0] else workdays.shift(days[0], steps)
    last = new[1] if days[1] == old[1] else workdays.shift(days[1], steps)
    return first, max(first, last)


def in_days(task_start, task_due):
    """The first and the last day of a task, as far as they are known; None if there is none"""
    first, last = task_start or task_due, task_due or task_start
    return (first, last) if first else None


def one_day_each(first, last):
    while first <= last:
        yield first
        first += timedelta(days=1)
