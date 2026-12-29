"""Meetings in calendar files: one alone, or those of a person with everything else."""

from workshop.ics import CalendarFile, at_time, escaped
from workshop.says import say

from .access import visible_meetings
from .models import Answer, Participant


def add_meeting(file, meeting):
    more = [f"LOCATION:{escaped(meeting.place)}"] if meeting.place else []
    file.add(
        "meeting",
        meeting.pk,
        meeting.title,
        at_time(meeting.starts, meeting.minutes),
        say("Meeting {number}, {name}", number=meeting.pk, name=meeting.project.name),
        f"/meeting/{meeting.pk}",
        *more,
        f"SEQUENCE:{meeting.version}",
    )


def file_of(request, meeting):
    file = CalendarFile(request)
    add_meeting(file, meeting)
    return file.answer(f"meeting-{meeting.pk}.ics", "attachment")


def meetings_of(person):
    """Those in which somebody takes part, unless they have said no"""
    coming = Participant.objects.filter(user=person).exclude(answer=Answer.NO)
    meetings = visible_meetings(person).filter(pk__in=coming.values("meeting"))
    meetings = meetings.filter(project__is_template=False)
    return meetings.select_related("project")
