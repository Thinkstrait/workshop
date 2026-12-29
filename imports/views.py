import hashlib
import json
from datetime import timedelta

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from custom.models import all_fields
from projects.access import open_project
from tasks.fields import LABELS
from tasks.services import Refused
from workshop.forms import BaseForm
from workshop.says import later, say, word

from .apply import Applying
from .checking import Checking, value_of
from .models import Import
from .reading import FIELDS, guess, read, text_of
from .undo import undo as take_back

MOST_SHOWN = 500  # errors on the page


class UploadForm(BaseForm):
    file = forms.FileField(
        label=later("CSV file"),
        max_length=255,
        allow_empty_file=True,
        help_text=later(
            "With headings in the first line. Commas, semicolons or tabs between the columns."
        ),
        error_messages={
            "required": later("Choose a file first."),
            "max_length": later("The name of the file is too long."),
        },
    )


def _open(request, key):
    project, rights = open_project(request.user, key)
    rights.require_work()
    return project, rights


def new_import(request, key):
    project, rights = _open(request, key)
    form = UploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        form = UploadForm(request.POST, request.FILES)
        if form.is_valid():
            upload = form.cleaned_data["file"]
            try:
                text = text_of(upload)
                read(text)
            except Refused as refusal:
                for field, reason in refusal.reasons:
                    form.add_error(field, reason)
            else:
                with transaction.atomic():
                    # Those that somebody has uploaded and then forgotten
                    limit = timezone.now() - timedelta(days=2)
                    project.imports.filter(done_at=None, at__lt=limit).delete()
                    made = project.imports.create(user=request.user, name=upload.name, text=text)
                return redirect("one-import", project.key, made.pk)
    return render(
        request,
        "imports/new_import.html",
        {"project": project, "rights": rights, "form": form, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


def one_import(request, key, pk):
    project, rights = _open(request, key)
    found = get_object_or_404(project.imports.filter(user=request.user), pk=pk)
    if found.done_at:
        messages.info(request, say("This file is brought in already."))
        return redirect("imports", project.key)
    headings, lines = read(found.text)
    own = {
        value_of(own): own.shown
        for own in all_fields()
        if own.seen_by(rights.manage) and own.in_project(project.pk) and not own.calculated
    }
    choices = [("", say("— not taken —"))]
    choices += [(name, word(name)) for name in FIELDS] + list(own.items())
    columns = guess(headings, own)
    skip, result, reasons = False, None, []
    if request.method == "POST":
        known = {name for name, _ in choices}
        columns = [request.POST.get(f"field-{i}", "") for i in range(len(headings))]
        columns = [name if name in known else "" for name in columns]
        skip = "skip_errors" in request.POST
        reasons = _double(columns, dict(choices))
        if not reasons:
            try:
                applying = Applying(
                    request.user, Checking(project, rights, columns, lines), found.name
                )
                if "import" in request.POST:
                    result, done, reasons = _bring_in(request, found, applying, skip)
                    if done:
                        return redirect("imports", project.key)
                else:
                    result = applying.try_out()
            except Refused as refusal:
                reasons = [reason for _, reason in refusal.reasons]
    return render(
        request,
        "imports/one_import.html",
        {
            "project": project,
            "rights": rights,
            "found": found,
            "columns": [
                {
                    "heading": heading or say("Column {i}", i=i + 1),
                    "name": f"field-{i}",
                    "chosen": columns[i],
                    "examples": _examples(lines, i),
                }
                for i, heading in enumerate(headings)
            ],
            "labels": [(name, _label(name, text)) for name, text in choices],
            "skip": skip,
            "result": result,
            "errors": result and result.errors[:MOST_SHOWN],
            "more_errors": result and max(len(result.errors) - MOST_SHOWN, 0),
            "bad_lines": result and len(result.errors),
            "seen": result and _digest(result),
            "lines": len(lines),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def _label(name, text):
    """What is chosen are the names of the API; behind them, those of our pages"""
    if name not in FIELDS or name.casefold() == LABELS.get(name, "").casefold():
        return text
    return f"{text} ({LABELS.get(name, 'our number')})"


def _double(columns, names):
    double = {name for name in columns if name and columns.count(name) > 1}
    return [
        say("Two columns can't both be “{names}”.", names=names[name]) for name in sorted(double)
    ]


def _examples(lines, i, most=3):
    found = []
    for line in lines[:50]:
        text = " ".join(line.cells[i].split()) if i < len(line.cells) else ""
        if text and text not in found:
            found.append(text if len(text) <= 40 else f"{text[:40]}…")
        if len(found) == most:
            break
    return found


def _digest(result):
    return hashlib.sha256(json.dumps(result.fingerprint).encode()).hexdigest()


def _bring_in(request, found, applying, skip):
    """Returns the result, whether it was done, and otherwise why not"""
    seen = request.POST.get("seen", "")
    with transaction.atomic():
        found = Import.objects.get(pk=found.pk)
        if found.done_at:  # clicked twice
            raise Refused((None, say("This file is brought in already.")))
        result, done = applying.really(
            lambda result: (
                _digest(result) == seen
                and (skip or not result.errors)
                and (result.new or result.changed)
            )
        )
        if done:
            found.done_at, found.text, found.before = timezone.now(), "", result.before
            found.new, found.changed = result.new, result.changed
            found.left_out = len(result.errors)
            found.save()
    if done:
        messages.success(
            request,
            say(
                "{name}: {new} new, {changed} changed.",
                name=found.name,
                new=result.new,
                changed=result.changed,
            ),
        )
        return result, True, []
    if _digest(result) != seen:
        return (
            result,
            False,
            [say("This would happen now, it isn't what you have seen before. Please check it.")],
        )
    if result.errors and not skip:
        return result, False, [
            say("Nothing was brought in, because there are errors. Correct the file, or tick “Leave out lines with errors”.")
        ]  # fmt: skip
    return result, False, [say("There is nothing to bring in.")]


@require_safe
def imports(request, key):
    return _imports_page(request, *_open_to_read(request, key))


def _open_to_read(request, key):
    project, rights = open_project(request.user, key)
    if not rights.reads_work:
        raise PermissionDenied(say("Only managers and workers of this project can do that."))
    return project, rights


def _imports_page(request, project, rights, reasons=()):
    done = project.imports.exclude(done_at=None).select_related("user", "undone_by").defer("before")
    done = list(done)
    for one in done:
        one.can_undo = not one.undone_at and _can_undo(one, request.user, rights)
    return render(
        request,
        "imports/imports.html",
        {"project": project, "rights": rights, "imports": done, "reasons": reasons},
        status=422 if reasons else 200,
    )


def _can_undo(done, user, rights):
    return rights.manage or (rights.work and done.user_id == user.pk)


@require_POST
def undo(request, key, pk):
    project, rights = _open(request, key)
    try:
        with transaction.atomic():
            done = get_object_or_404(project.imports.exclude(done_at=None), pk=pk)
            if not _can_undo(done, request.user, rights):
                raise PermissionDenied(
                    say("Only who has brought it in, or a manager, can undo it.")
                )
            made, touched = take_back(done, request.user)
    except Refused as refusal:
        return _imports_page(request, project, rights, [reason for _, reason in refusal.reasons])
    messages.success(
        request,
        say(
            "{name} is undone. New tasks removed: {made}. Others put back as they were: {touched}.",
            name=done.name,
            made=made,
            touched=touched,
        ),
    )
    return redirect("imports", project.key)
