"""Who already has another meeting at the same time, in any project. It is allowed all the same."""

from collections import defaultdict
from datetime import timedelta

from people.models import choice_labels
from projects.access import visible_projects
from workshop.says import listed, say

from .models import Answer, Participant

MANY = 5  # more days than this are not listed in a sentence


def clashes_of(meetings, viewer):
    """One sentence for each person. Whoever has said no doesn't take part. A meeting that the
    viewer can't see isn't named, and neither is its project."""
    meetings = list(meetings)
    if not meetings:
        return []
    coming = Participant.objects.exclude(user=None).exclude(answer=Answer.NO)
    ours = list(coming.filter(meeting__in=meetings).select_related("user", "meeting"))
    around = timedelta(days=1)  # one can go on after midnight
    days = [meeting.day for meeting in meetings]
    others = defaultdict(list)  # {(number of the person, day): meetings}
    for other in coming.filter(
        user__in={one.user_id for one in ours},
        meeting__day__range=(min(days) - around, max(days) + around),
    ).select_related("meeting__project"):
        others[other.user_id, other.meeting.day].append(other.meeting)

    found, people = defaultdict(list), {}
    for one in ours:
        here = one.meeting
        for day in (here.day - around, here.day, here.day + around):
            for other in others[one.user_id, day]:
                if other.pk != here.pk and here.starts < other.ends and other.starts < here.ends:
                    people[one.user_id] = one.user
                    found[one.user_id].append((here, other))
    labels = choice_labels(people.values())
    seen = set(visible_projects(viewer).values_list("pk", flat=True))
    return [
        _sentence(labels[pk], found[pk], seen, len(meetings) > 1)
        for pk in sorted(found, key=lambda pk: labels[pk].casefold())
    ]


def _sentence(name, pairs, seen, several):
    parts = []
    for here, other in sorted(pairs, key=lambda pair: (pair[0].order, pair[1].order)):
        if other.project_id in seen:
            text = f"“{other.title}” ({other.project.name}, {other.day} {other.begin:%H:%M})"
        else:
            text = say("one that you can't see")
        parts.append(f"{here.day}: {text}" if several else text)
    parts = list(dict.fromkeys(parts))
    more = say("; and {parts} more", parts=len(parts) - MANY) if len(parts) > MANY else ""
    return say(
        "{name} already has another meeting at that time: {parts}{more}.",
        name=name,
        parts=listed(parts[:MANY], "; "),
        more=more,
    )
