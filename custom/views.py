from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from people.views import require_admin
from workshop.says import say

from .forms import (
    EntryForm,
    FieldForm,
    FixedForm,
    FromStartForm,
    ParentForm,
    StatusForm,
    StepForm,
    TypeForm,
)
from .models import Entry, Field, Fixed, Kind, Status, Step, TaskType, find
from .steps import steps_of, who


def types(request, pk=None):
    """The list with the form for a new one, or the form for one of them."""
    require_admin(request.user)
    kind = get_object_or_404(TaskType, pk=pk) if pk else None
    form = TypeForm(request.POST or None, type=kind)
    if request.method == "POST":
        with transaction.atomic():
            saved = form.save() if form.is_valid() else None
        if saved:
            messages.success(request, say("The type “{saved}” is saved.", saved=saved))
            return redirect("types")
    return render(
        request,
        "custom/edit_type.html" if kind else "custom/types.html",
        {"form": form, "type": kind, "types": TaskType.objects.all(), "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


@require_POST
@transaction.atomic
def type_up(request, pk):
    require_admin(request.user)
    _move_up(TaskType, pk)
    return redirect("types")


def _move_up(model, pk):
    things = list(model.objects.all())
    place = things.index(get_object_or_404(model, pk=pk))
    if place:
        things.insert(place - 1, things.pop(place))
    for position, thing in enumerate(things):
        thing.position = position
    model.objects.bulk_update(things, ["position"])


def statuses(request, pk=None):
    """The list with the form for a new one, or the form for one of them."""
    require_admin(request.user)
    # Those from the start can't be changed.
    status = get_object_or_404(Status, pk=pk, pk__gt=Status.CANCELLED) if pk else None
    return _status_page(request, StatusForm(request.POST or None, status=status), status)


def german_status(request, pk):
    """The German name of a status from the start"""
    require_admin(request.user)
    status = get_object_or_404(Status, pk=pk, pk__lte=Status.CANCELLED)
    return _status_page(request, FromStartForm(request.POST or None, status=status), status)


def _status_page(request, form, status):
    if request.method == "POST":
        with transaction.atomic():
            saved = form.save() if form.is_valid() else None
        if saved:
            messages.success(request, say("The status “{saved}” is saved.", saved=saved))
            return redirect("statuses")
    return render(
        request,
        "custom/edit_status.html" if status else "custom/statuses.html",
        {
            "form": form,
            "status": status,
            "statuses": Status.objects.all(),
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_POST
@transaction.atomic
def status_up(request, pk):
    require_admin(request.user)
    _move_up(Status, pk)
    return redirect("statuses")


STEP_FORMS = {"form": StepForm, "fixed_form": FixedForm, "parent_form": ParentForm}


def steps(request, part="form"):
    """Three forms and what was entered with them. Each one is sent to its own address."""
    require_admin(request.user)
    if request.method == "POST":
        with transaction.atomic():
            form = STEP_FORMS[part](request.POST)
            saved = form.save() if form.is_valid() else None
        if saved:
            messages.success(request, say("Saved."))
            # Mostly there is more to enter for the same type.
            request.session["steps_type"] = (saved if part == "parent_form" else saved.type).name
            return redirect("steps")
    elif part != "form":
        return redirect("steps")
    types = TaskType.objects.select_related("after_subtasks")
    last = find(types, request.session.get("steps_type", ""))
    start = {name: last.name for name in ("type", "fixed_type", "parent_type")} if last else {}
    if last and last.after_subtasks:
        start["parent_status"] = last.after_subtasks.name
    forms = {name: kind(initial=start) for name, kind in STEP_FORMS.items()}
    reasons = []
    if request.method == "POST":
        forms[part], reasons = form, form.reasons()
    return render(
        request,
        "custom/steps.html",
        {
            **forms,
            "steps": Step.objects.select_related("type", "old", "new", "own", "give_person"),
            "fixed": Fixed.objects.select_related("type", "status", "own"),
            "types": types,
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


@require_POST
def remove_step(request, pk, model):
    require_admin(request.user)
    with transaction.atomic():
        get_object_or_404(model, pk=pk).delete()
    return redirect("steps")


@require_safe
def way(request, name):
    """For everybody: who can take which step of a type."""
    types = list(TaskType.objects.all())
    kind = find(types, name)
    if kind is None:
        raise Http404
    steps, statuses = steps_of(kind.pk), list(Status.objects.all())
    return render(
        request,
        "custom/way.html",
        {
            "type": kind,
            "types": types,
            "everything": not steps,
            "statuses": statuses,
            "rows": [(old, [(new, who(steps, old, new)) for new in statuses]) for old in statuses],
        },
    )


def fields(request):
    require_admin(request.user)
    form = FieldForm(request.POST or None)
    if request.method == "POST" and _save(request, form):
        return redirect("fields")
    rows = Field.objects.select_related("first", "second").prefetch_related(
        "types", "projects", "entries"
    )
    return render(
        request,
        "custom/fields.html",
        {"form": form, "fields": rows, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


def field(request, pk):
    require_admin(request.user)
    form = FieldForm(request.POST or None, field=get_object_or_404(Field, pk=pk))
    if request.method == "POST" and _save(request, form):
        return redirect("fields")
    return _field_page(request, pk, form)


def _save(request, form):
    with transaction.atomic():
        saved = form.save() if form.is_valid() else None
    if saved:
        messages.success(request, say("The field “{saved}” is saved.", saved=saved))
    return saved


def _field_page(request, pk, form=None, entry_form=None, reasons=()):
    field = get_object_or_404(Field, pk=pk)
    entries = field.entries.all() if field.kind == Kind.CHOICE else []
    form = form or FieldForm(field=field)
    reasons = reasons or (entry_form or form).reasons()
    return render(
        request,
        "custom/edit_field.html",
        {
            "field": field,
            "form": form,
            "entries": [
                entry_form if entry_form and entry_form.entry == entry else EntryForm(entry=entry)
                for entry in entries
                if entry.active
            ],
            "taken_out": [entry for entry in entries if not entry.active],
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def entry(request, pk, entry):
    require_admin(request.user)
    if request.method != "POST":
        return redirect("field", pk)
    with transaction.atomic():
        found = get_object_or_404(Entry, field=pk, pk=entry, active=True)
        form = EntryForm(request.POST, entry=found)
        if form.is_valid():
            found.rename(form.cleaned_data["entry_name"])
            found.save()
            messages.success(request, say("The entry “{found}” is saved.", found=found))
            return redirect("field", pk)
    return _field_page(request, pk, entry_form=form)


def remove_entry(request, pk, entry):
    """Tasks that have it keep it."""
    require_admin(request.user)
    if request.method != "POST":
        return redirect("field", pk)
    with transaction.atomic():
        found = get_object_or_404(Entry.objects.select_related("field"), field=pk, pk=entry)
        if not found.field.entries.filter(active=True).exclude(pk=entry).exists():
            reasons = [say("A choice needs at least one entry. Add another one first.")]
            return _field_page(request, pk, reasons=reasons)
        found.active = False
        found.save()
        if found.field.from_start == found.raw:
            found.field.from_start = ""
            found.field.save()
            messages.info(request, say("It was the value from the start; now there is none."))
    messages.success(request, say("The entry “{found}” can't be chosen any more.", found=found))
    return redirect("field", pk)
