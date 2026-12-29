"""Pages without signing in: the link of an invitation, the public form of a project, and the report
behind a secret link. Whoever knows the address is in."""

from django.conf import settings
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_safe

from people.signing import first_step_done
from tasks.services import Refused
from workshop.says import say
from workshop.uploads import files_go_too

from . import services
from .forms import AnswerForm, KnownPasswordForm, PasswordForm, PublicReportForm
from .models import Door, Invitation, Report
from .views import report_context, saved_file

# The invitation


def _invitation(secret):
    """None if it was used, replaced or taken back, or if its days are over"""
    found = Invitation.objects.select_related("access__user", "access__project", "made_by")
    one = found.filter(secret=secret).first()
    if one is None or one.expired or one.access.project.is_template:
        return None
    return one


@login_not_required
def invitation(request, secret):
    one = _invitation(secret)
    if one is None or one.access.user.locked:
        reason = say(
            "This link doesn't work any more: it can be used once, and for 7 days. If you have an account already, sign in. Otherwise ask for a new link."
        )
        return render(request, "clients/gone.html", {"reasons": [reason]}, status=410)
    client = one.access.user
    known = client.has_usable_password()
    form = (KnownPasswordForm if known else PasswordForm)(request.POST or None, client=client)
    if request.method == "POST" and form.is_valid():
        # Hashing is slow on purpose, so it happens before the database is locked.
        password_hash = None if known else make_password(form.cleaned_data["password"])
        with transaction.atomic():
            one = _invitation(secret)  # somebody can have been quicker
            if one and one.access.user.has_usable_password() == known:
                client = services.enter(one, password_hash)
                if first_step_done(request, client, "/client"):
                    return redirect("client")
                return redirect("login-code")
        return redirect("invitation", secret)
    return render(
        request,
        "clients/invitation.html",
        {"client": client, "project": one.access.project, "known": known, "form": form,
         "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )  # fmt: skip


# The form for everybody


def _address(request):
    """From where it comes. What the browser says about that itself can be made up, so it only counts
    what our own web server in front has added, and only if there is one."""
    if settings.BEHIND_PROXY:
        passed_on = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
        if passed_on:
            return services.network_of(passed_on)
    return services.network_of(request.META.get("REMOTE_ADDR", ""))


def _door(secret):
    """A form that is switched off looks like one that doesn't exist."""
    found = Door.objects.select_related("project").filter(form_secret=secret, public_form=True)
    door = found.filter(project__archived_at=None, project__is_template=False).first()
    if door is None:
        raise Http404
    return door


@login_not_required
def form(request, secret):
    door = _door(secret)
    entries = PublicReportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and entries.is_valid():
        values = entries.cleaned_data
        try:
            with files_go_too() as files, transaction.atomic():
                made = services.guest_report(
                    _door(secret), values["name"], _address(request), values, files
                )
        except Refused as refusal:
            for _, reason in refusal.reasons:
                entries.add_error(None, reason)
        else:
            return redirect(f"{reverse('guest-report', args=[made.secret])}?new=1")
    return render(
        request,
        "clients/form.html",
        {"project": door.project, "form": entries, "reasons": entries.reasons()},
        status=422 if entries.errors else 200,
    )


# The report behind a secret link


def _report(secret):
    found = Report.objects.select_related("task__status", "task__project", "project", "user")
    return get_object_or_404(found, secret=secret)


@login_not_required
def report(request, secret):
    return _report_page(request, _report(secret))


def _report_page(request, found, form=None):
    context = report_context(found) | {
        "form": form or AnswerForm(),
        "link": request.build_absolute_uri(reverse("guest-report", args=[found.secret])),
        "is_new": "new" in request.GET,
        "reasons": form.reasons() if form else (),
    }
    return render(request, "clients/guest_report.html", context, status=422 if form else 200)


@login_not_required
def answer(request, secret):
    found = _report(secret)
    if request.method != "POST":
        return redirect("guest-report", secret)
    form = AnswerForm(request.POST)
    if not form.is_valid():
        return _report_page(request, found, form)
    with transaction.atomic():
        services.answer(_report(secret), form.cleaned_data["answer"])
    return redirect("guest-report", secret)


@login_not_required
@require_safe
def photo(request, secret, pk):
    found = _report(secret)
    one = get_object_or_404(found.task.attachments, pk=pk, added_by=found.user)
    return saved_file(one.file, one.name)
