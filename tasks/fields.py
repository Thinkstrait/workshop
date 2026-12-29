"""The fields of a task that people change: their names and how their values are written."""

from datetime import date
from decimal import Decimal

from custom.models import Status, TaskType, find
from people.models import Team, choice_labels
from projects.workdays import workdays_of
from workshop.says import comma, is_german, later, read_day, shown, word

from .models import Task

LABELS = {
    "title": later("Title"),
    "description": later("Description"),
    "type": later("Type"),
    "status": later("Status"),
    "priority": later("Priority"),
    "assignee": later("Assigned to"),
    "start": later("First day"),
    "due": later("Last day"),
    "estimate": later("Estimate (hours)"),
    "percent": later("Done (percent)"),
    "parent": later("Parent task"),
    "points": later("Points"),
    "stretch": later("Stretch"),
    "milestone": later("Milestone"),
    "client_text": later("Text for the client"),
    "for_clients": later("Visible for clients"),
    "reference": later("Reference"),  # not on the pages: other programs and files set it
}
# The fields that the administrator makes are in custom.models.

# Not fields that somebody can type, but also in the history
IN_HISTORY = LABELS | {
    "skills": later("Needed skills"),
    "skill_reason": later("Given without the skill"),
    "project": later("Project"),
    "bin": later("In the bin"),
    "approval": later("Approval"),
    "accepted": later("Accepted by the client"),
}

# Not one of them: it is another way to enter the last day, and shown as it comes out.
DAYS_LABEL = later("Working days")

# As soon as a task has subtasks, these follow from them (see tasks.network).
CALCULATED = ["start", "due", "estimate", "percent"]


def value_of(task, field):
    """Whom the task is given to can be a person or a team; all else is what the task has."""
    return task.given_to if field == "assignee" else getattr(task, field)


TEAM = "team-"


def key_of(who):
    """How a person or a team is sent in a form: 3 or team-3; empty for nobody."""
    if who is None:
        return ""
    return f"{TEAM}{who.pk}" if isinstance(who, Team) else str(who.pk)


def labels_of(people, teams):
    """{key: name}, for choosing"""
    labels = {str(pk): label for pk, label in choice_labels(people).items()}
    return labels | {key_of(team): str(team) for team in teams}


def as_text(value):
    """A value as people read it, on the page and in the history."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value  # a text that say() has made stays one
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value else "0"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Task):
        return str(value.pk)
    return str(value)


def days_of(task, workdays=None):
    """Its length: the working days from the first to the last one, as they are free or not now.
    None if one of them is missing."""
    if not (task.start and task.due):
        return None
    return (workdays or workdays_of(task.project)).count(task.start, task.due)


def number_in(text):
    """The number of a task as people type it, 12 or #12; None if it isn't one."""
    digits = text.strip().removeprefix("#")
    return int(digits) if digits.isascii() and digits.isdigit() and len(digits) < 19 else None


def here(field, text):
    """What as_text has made of a value of this field, in the present language"""
    if not is_german() or not text:
        return text
    if field in ("start", "due"):
        return shown(read_day(text))
    if field in ("estimate", "percent"):
        return comma(text)
    if field in ("priority", "for_clients", "bin", "accepted"):
        return word(text)
    if field in ("status", "type"):
        thing = find((Status if field == "status" else TaskType).objects.all(), text)
        return thing.shown if thing else text
    return text


def texts_here(task):
    """Like texts_of, for reading"""
    texts = texts_of(task) | {"status": task.status.shown, "type": task.type.shown}
    return {field: here(field, text) if text else "" for field, text in texts.items()}


def texts_of(task):
    return {field: as_text(value_of(task, field)) for field in LABELS}


def entries_of(task):
    """The values as they stand in the form: like the texts, but the person or team by its key and
    the milestone by its number."""
    keys = {"assignee": key_of(task.given_to), "milestone": as_text(task.milestone_id)}
    return texts_of(task) | keys
