"""What stands on the agenda of a meeting. Only for reading, except keep().

In a series, every point that wasn't dealt with in the meeting before is taken over. As long as
nobody has changed anything in the later meeting, this is worked out whenever somebody looks. So
the agenda is always right, also when the earlier meeting is still going on or when one between is
moved, deleted or never held."""

from collections import defaultdict
from datetime import timedelta

from django.db.models import Exists, OuterRef, Q

from .models import Entry, EntryKind, Meeting, Point


def before(meeting):
    """The earlier ones in its series, in their order"""
    if not meeting.series_id:
        return Meeting.objects.none()
    earlier = Q(day__lt=meeting.day) | Q(day=meeting.day, begin__lt=meeting.begin)
    earlier |= Q(day=meeting.day, begin=meeting.begin, pk__lt=meeting.pk)
    return Meeting.objects.filter(earlier, series=meeting.series_id)


def agenda_of(meeting):
    """The points in their order. Those that were only just taken over have no number (pk) yet."""
    meetings = [*before(meeting), meeting]
    # What was closed once has its whole agenda, so nothing before it matters.
    settled = [i for i, one in enumerate(meetings) if one.settled]
    meetings = meetings[settled[-1] :] if settled else meetings
    stored = defaultdict(list)
    entries = Entry.objects.filter(point=OuterRef("pk"))
    for point in (
        Point.objects.filter(meeting__in=meetings)
        .annotate(has_entries=Exists(entries))
        .select_related("task__status", "presenter")
    ):
        stored[point.meeting_id].append(point)
    agenda = []
    for one in meetings:
        agenda = _next(one, stored[one.pk], [point for point in agenda if not point.dealt_with])
    return agenda


def _next(meeting, stored, open_ones):
    if meeting.settled:
        return [point for point in stored if not point.removed]
    known, wanted = {point.root for point in stored}, {point.root for point in open_ones}
    return [_taken_over(point, meeting) for point in open_ones if point.root not in known] + [
        point
        for point in stored
        if not point.removed and (not point.carried or point.root in wanted or _used(point))
    ]


def _used(point):
    """If it is dealt with in the meeting before after all, it stays here only with a reason."""
    return point.dealt_with or point.text or point.has_entries


def _taken_over(point, meeting):
    return Point(
        meeting=meeting,
        root=point.root,
        carried=True,
        title=point.title,
        task=point.task,
        minutes=point.minutes,
        presenter=point.presenter,
        presenter_guest=point.presenter_guest,
    )


def keep(meeting):
    """Writes the agenda down as it is now, before something in it is changed. Returns it."""
    agenda = agenda_of(meeting)
    here = [point.pk for point in agenda if point.pk]
    meeting.points.filter(removed=False).exclude(pk__in=here).delete()
    for position, point in enumerate(agenda, 1):
        if point.pk is None or point.position != position:
            point.position = position
            point.save()
    return agenda


def times_of(meeting, agenda):
    """When each point begins, and by how many minutes all together are longer than the meeting"""
    times, now = [], meeting.starts
    for point in agenda:
        times.append(f"{now:%H:%M}")
        now += timedelta(minutes=point.minutes)
    return times, max(int((now - meeting.ends).total_seconds()) // 60, 0)


def first_days(agenda):
    """{root: the day of the meeting for which the point was made}"""
    roots = [point.root for point in agenda if point.carried]
    return dict(Point.objects.filter(pk__in=roots).values_list("pk", "meeting__day"))


def still_open(meeting):
    """The things to do from the earlier meetings of the series that aren't done yet"""
    entries = Entry.objects.filter(kind=EntryKind.TO_DO, point__meeting__in=before(meeting))
    entries = entries.filter(Q(task=None) | Q(task__status__closed=False))
    return entries.select_related("point__meeting", "task__status", "person").order_by("due", "pk")
