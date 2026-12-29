"""The minutes as a PDF file"""

from django.utils import timezone

from money.pdf import Paper
from workshop.says import listed, say
from workshop.says import shown as shown_text

from .models import EntryKind


def _day(moment):
    return shown_text(timezone.localdate(moment))


def pdf_of(shown):
    meeting = shown.meeting
    paper = Paper(f"{meeting.title}, {shown_text(meeting.day)}")
    paper.add_page()
    paper.paragraph(meeting.title, 18, "B", 9)
    paper.ln(2)
    paper.paragraph(say("Project: {name}", name=meeting.project.name))
    paper.paragraph(
        say(
            "Day: {day}, {starts} to {ends}",
            day=meeting.day,
            starts=f"{meeting.starts:%H:%M}",
            ends=f"{meeting.ends:%H:%M}",
        )
    )
    if meeting.place:
        paper.paragraph(say("Place: {place}", place=meeting.place))
    if shown.present or meeting.closed:
        paper.paragraph(
            say("Was there: {present}", present=", ".join(shown.present) or say("nobody"))
        )
        if shown.absent:
            paper.paragraph(say("Was not there: {absent}", absent=listed(shown.absent)))
    elif shown.absent:  # nobody has been ticked yet, so nobody knows
        paper.paragraph(say("Takes part: {absent}", absent=listed(shown.absent)))
    if meeting.writer:
        paper.paragraph(say("Minutes: {name}", name=meeting.writer.name))
    paper.paragraph(
        say("Closed on {closed_at}", closed_at=_day(meeting.closed_at))
        if meeting.closed
        else say("The minutes are not closed yet.")
    )
    for number, row in enumerate(shown.rows, 1):
        _point(paper, number, row)
    _afterwards(paper, meeting)
    return bytes(paper.output())


def _point(paper, number, row):
    if paper.will_page_break(24):  # a heading isn't left alone at the end of a page
        paper.add_page()
    paper.ln(5)
    point = row.point
    paper.paragraph(f"{number}. {row.title}", 11.5, "B")
    about = [
        say("{begins}, {minutes} minutes", begins=row.begins, minutes=point.minutes),
        point.presenter_name,
    ]
    if row.task:
        about.append(say("task {number}, {status}", number=row.task.pk, status=row.task.status))
        if row.then:
            about.append(say("when the minutes were closed: {then}", then=row.then))
    paper.paragraph(", ".join(filter(None, about)), 8.5, height=5)
    if point.text:
        paper.ln(1)
        paper.paragraph(point.text)
    for entry in row.entries:
        paper.ln(1)
        if entry.kind == EntryKind.DECISION:
            instead = (
                say(" (replaces {label})", label=entry.replaces.label) if entry.replaces else ""
            )
            paper.paragraph(
                say(
                    "Decision {label}: {text}{instead}",
                    label=entry.label,
                    text=entry.text,
                    instead=instead,
                )
            )
        elif entry.kind == EntryKind.TO_DO:
            until = entry.due
            paper.paragraph(
                say(
                    "To do: {text}\n→ {person_name}, until {until}",
                    text=entry.text,
                    person_name=entry.person_name,
                    until=until,
                )
            )
        else:
            paper.paragraph(say("Information: {text}", text=entry.text))


def _afterwards(paper, meeting):
    objections = meeting.objections.select_related("user")
    if objections:
        paper.ln(7)
        paper.paragraph(say("Objections"), 11.5, "B")
    for one in objections:
        paper.ln(1)
        paper.paragraph(f"{one.user.name}, {_day(one.at)}: {one.text}")
    reopenings = meeting.reopenings.select_related("user").prefetch_related("changes__user")
    if reopenings:
        paper.ln(7)
        paper.paragraph(say("Changed after closing"), 11.5, "B")
    for one in reopenings:
        paper.ln(1)
        paper.paragraph(
            say(
                "Opened again by {name}, {at}: {reason}",
                name=one.user.name,
                at=_day(one.at),
                reason=one.reason,
            )
        )
        for change in one.changes.all():
            paper.paragraph(
                say(
                    "{what}\nBefore: {before}\nAfter: {after}",
                    what=change.what,
                    before=change.before or "–",
                    after=change.after or "–",
                ),
                8.5,
                height=5,
            )
