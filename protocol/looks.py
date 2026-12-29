"""Pages and files that show data about other people, and files with which data are taken out: opening
one of them comes into the protocol."""

from django.db import transaction

from people.models import User
from projects.access import managed_projects
from workshop.says import say

from .book import note
from .models import Kind


def _of_others(user):
    """Whether they see more than their own hours, see hours.report"""
    return user.is_admin or managed_projects(user).exists()


def _months(request, **values):
    number = request.GET.get("person", "")
    if number.isdecimal() and int(number) != request.user.pk:
        return say("Looked at the months of {person}", person=User(pk=int(number)))


def _month(request, pk, **values):
    from hours.models import Month

    month = Month.objects.filter(pk=pk).first()
    return month and say(
        "Looked at {month} of {person}", month=month.first, person=User(pk=month.user_id)
    )


def _week(request, pk, **values):
    if pk != request.user.pk:
        return say(
            "Looked at the week {monday} of {person}", monday=values["monday"], person=User(pk=pk)
        )


def _hours(request, **values):
    if _of_others(request.user):
        return say("Looked at the hours of others")


def _hours_file(request, **values):
    if _of_others(request.user):
        return say("Loaded the hours of others as a CSV file")
    return say("Loaded the own hours as a CSV file")


# {address as in workshop.urls: message, or a function that gives one or None}
LOOKS = {
    "absence-requests": say("Looked at the requests for holidays"),
    "approve": say("Looked at the months that wait for approval"),
    "missing": say("Looked at who hasn't handed in their month"),
    "time-history": say("Looked at the history of the hours"),
    "rates": say("Looked at the rates of all people"),
    "all-keys": say("Looked at the keys of all people"),
    "months": _months,
    "approve/<int:pk>": _month,
    "workload/<int:pk>/<str:monday>": _week,
    "hours": _hours,
    "hours.csv": _hours_file,
    "tasks.csv": say("Loaded a list of tasks as a CSV file"),
    "table.csv": say("Loaded a table as a CSV file"),
    "p/<str:key>/tasks.csv": lambda request, key: say(
        "Loaded the tasks of {project} as a CSV file", project=key.upper()
    ),
    "p/<str:key>/take-out/zip": lambda request, key: say(
        "Took out the project {project} as a ZIP file", project=key.upper()
    ),
}


def note_look(request, response):
    match = request.resolver_match
    if (
        request.method != "GET"
        or response.status_code != 200
        or not match
        or match.route not in LOOKS
    ):
        return
    found = LOOKS[match.route]
    if callable(found):
        found = found(request, **match.kwargs)
    if found:
        with transaction.atomic():
            note(Kind.PERSONAL, request.user, found)
