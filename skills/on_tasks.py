"""Whether somebody can do what a task asks for. tasks.services asks here before a task is given to
a person."""

from collections import defaultdict

from django.utils import timezone

from workshop.says import say

from .models import NeededSkill, PersonSkill


def last_day_of(task):
    """The day on which a skill still has to be valid"""
    return task.due or max(task.start or timezone.localdate(), timezone.localdate())


def lacking(task, people, day=None):
    """{number of a person: [what is missing, as a part of a sentence]}, for each of these people.
    day: the end of the task, if it is about to be another one"""
    needed = list(NeededSkill.objects.filter(task=task).select_related("skill"))
    numbers = [getattr(person, "pk", person) for person in people]
    if not needed:
        return {number: [] for number in numbers}
    day = day or last_day_of(task)
    has = defaultdict(dict)
    skills = [one.skill_id for one in needed]
    for one in PersonSkill.objects.filter(user__in=numbers, skill__in=skills):
        has[one.user_id][one.skill_id] = one
    return {
        number: [
            f"{one}{why}"
            for one in needed
            if (why := _why_not(has[number].get(one.skill_id), one.level, day)) is not None
        ]
        for number in numbers
    }


def _why_not(own, level, day):
    if own is None:
        return ""
    if own.level < level:
        return say(", has only {level}", level=own.level)
    if own.valid_until and own.valid_until < day:
        return say(", valid only until {valid_until}", valid_until=own.valid_until)
    return None
