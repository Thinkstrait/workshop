from datetime import date

from django.core.paginator import Paginator
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from people.models import User
from people.views import require_admin

from .book import entries, first_wrong
from .forms import FilterForm
from .models import Kind

PER_PAGE = 100


@require_safe
def protocol(request):
    return _page(request)


@require_POST
def check(request):
    return _page(request, first_wrong=first_wrong(), checked=True)


def _page(request, **more):
    require_admin(request.user)
    form = FilterForm(request.GET)
    valid = form.is_valid()
    people = User.objects.in_bulk()
    found = list(_filtered(form.cleaned_data, people)) if valid else []
    found.reverse()  # what was last is what people look for
    page = Paginator(found, PER_PAGE).get_page(request.GET.get("page"))
    rows = [
        {
            "number": entry.number,
            "at": entry.at,
            "kind": Kind(entry.kind).label if entry.kind in Kind.values else entry.kind,
            "person": people.get(entry.person) or (entry.person or ""),
            "text": entry.text(people),
        }
        for entry in page
    ]
    pages = request.GET.copy()
    pages.pop("page", None)
    context = {
        "form": form,
        "reasons": form.reasons(),
        "rows": rows,
        "page": page,
        "pages": f"{pages.urlencode()}&" if pages else "",
        "names": sorted({person.name for person in people.values() if not person.left_at}),
    }
    return render(request, "protocol/protocol.html", context | more, status=200 if valid else 422)


def _filtered(values, people):
    day, kind, typed = values["filter_day"], values["filter_kind"], values["filter_person"].strip()
    wanted = None
    if typed:
        typed = typed.casefold()
        wanted = {
            person.pk
            for person in people.values()
            if typed in person.name.casefold() or typed in person.shown_email.casefold()
        }
    for entry in entries():
        if day and (entry.at is None or _day(entry.at) != day):
            continue
        if kind and entry.kind != kind:
            continue
        if wanted is not None and not entry.people & wanted:
            continue
        yield entry


def _day(moment) -> date:
    return timezone.localdate(moment)
