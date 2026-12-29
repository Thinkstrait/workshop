"""What's going on, in a project or everywhere"""

from itertools import groupby

from django import forms
from django.shortcuts import render
from django.views.decorators.http import require_safe

from projects.access import open_project, reported_projects, visible_projects
from tasks.forms import PersonField
from workshop.forms import BaseForm
from workshop.says import later

from .sources import SOURCES, Scope, newest

ON_A_PAGE = 100
MOST_PAGES = 100  # everything before is read again for each page


class FilterForm(BaseForm):
    filter_person = PersonField(
        label=later("Person"),
        empty_label=later("— everybody —"),
        error_messages={"invalid_choice": later("Person: choose somebody from the list.")},
    )
    filter_kind = forms.ChoiceField(
        label=later("Kind"),
        choices=[("", later("— everything —")), *((kind, later(kind)) for kind in SOURCES)],
        required=False,
        error_messages={"invalid_choice": later("Kind: choose one from the list.")},
    )

    def __init__(self, data, *, people):
        super().__init__(data)
        self.fields["filter_person"].offer(people)


@require_safe
def activity(request, key=None):
    project = rights = None
    projects = reported_projects(request.user)
    if key is not None:
        project, rights = open_project(request.user, key)
        projects = visible_projects(request.user).filter(pk=project.pk)
    scope = Scope(request.user, projects, whole_firm=project is None)
    form = FilterForm(request.GET, people=scope.people())
    page = request.GET.get("page", "")
    page = min(max(int(page), 1), MOST_PAGES) if page.isdecimal() and len(page) < 9 else 1
    rows = []
    if form.is_valid():
        values = form.cleaned_data
        # One more than is shown: then there is another page.
        count = page * ON_A_PAGE + 1
        rows = newest(scope, count, values["filter_person"], values["filter_kind"])
    begin = (page - 1) * ON_A_PAGE
    shown = rows[begin : begin + ON_A_PAGE]
    entries = request.GET.copy()
    entries.pop("page", None)
    return render(
        request,
        "activity/activity.html",
        {
            "project": project,
            "rights": rights,
            "form": form,
            "days": [(day, list(group)) for day, group in groupby(shown, lambda row: row.day)],
            "filtered": bool(entries),
            "newer": page - 1,
            "older": page + 1 if len(rows) > begin + ON_A_PAGE and page < MOST_PAGES else None,
            "query": f"{entries.urlencode()}&" if entries else "",
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )
