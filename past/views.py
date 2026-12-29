"""What the history of a project says: how it stood on each day, and how long tasks take"""

from datetime import date, timedelta

from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_safe

from custom.models import TaskType
from projects.access import open_project
from workshop.forms import BaseForm, day_field
from workshop.says import later, say

from .chart import Chart
from .how_long import WEEKS, HowLong, forecast_of
from .over_time import by_day

AT_FIRST = timedelta(days=29)  # the present day and so many before it
LONGEST = 3700  # days


class PeriodForm(BaseForm):
    def clean(self):
        values = super().clean()
        first, last = values.get("from"), values.get("to")
        if first and last and last < first:
            self.add_error("to", say("To: this day is before the first one."))
        return values


# In the address they are called "from" and "to", and "from" can't be a name in a class.
PeriodForm.base_fields = {"from": day_field(later("From")), "to": day_field(later("To"))}


def _period(data, **initial):
    """A form with what the address asks for, or with the days to begin with. The names are "from" and
    "to", like in the address."""
    asked = "from" in data or "to" in data
    return PeriodForm(data if asked else {name: day or "" for name, day in initial.items()})


@require_safe
def over_time(request, key):
    project, rights = open_project(request.user, key)
    today = timezone.localdate()
    form = _period(request.GET, **{"from": today - AT_FIRST, "to": today})
    days, future = [], False
    if form.is_valid():
        last = form.cleaned_data["to"] or today
        first = form.cleaned_data["from"] or max(last, date.min + AT_FIRST) - AT_FIRST
        if (last - first).days >= LONGEST:
            form.add_error("from", say("From: choose at most ten years."))
        else:
            future, last = last > today, min(last, today)
            days = by_day(project, first, last)
    return render(
        request,
        "past/over_time.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "days": days,
            "chart": Chart(days) if days else None,
            "today": today,
            "future": future,
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_safe
def how_long(request, key):
    project, rights = open_project(request.user, key)
    today = timezone.localdate()
    form = _period(request.GET, **{"from": today - timedelta(days=364), "to": today})
    context = {"project": project, "rights": rights, "form": form, "today": today, "weeks": WEEKS}
    if form.is_valid():
        values = form.cleaned_data
        unused = project.unused_types.values_list("pk", flat=True)
        types = list(TaskType.objects.exclude(pk__in=list(unused)))
        found = HowLong(project, types, values["from"], values["to"])
        forecast = forecast_of(project, found.closings)
        context |= {
            "rows": sorted(found.rows.values(), key=lambda row: (row.type.position, row.type.pk)),
            "forecast": forecast,
            "answers": [
                (name, getattr(forecast, name), about)
                for name, about in (
                    ("best", say("if every week is like the third best one")),
                    ("middle", say("if every week is like the average")),
                    ("worst", say("if every week is like the third worst one")),
                )
            ],
        }
    context["reasons"] = form.reasons()
    return render(request, "past/how_long.html", context, status=422 if form.errors else 200)
