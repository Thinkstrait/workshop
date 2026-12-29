from django.contrib import auth, messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.hashers import make_password
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from absences.days import years_of
from protocol.book import note
from protocol.models import Kind as Entry
from workshop.amounts import shortest
from workshop.says import say

from . import second_step, signing
from .forms import BackupForm, LoginForm, SignupForm
from .models import Kind, SignInRules, User
from .security_views import page_after

LINK = "password-link"  # in the session until it was shown


def require_admin(user):
    if not user.is_admin:
        raise PermissionDenied(say("Only the administrator can do that."))


@login_not_required
def signup(request):
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # Hashing is slow on purpose, so it happens before the database is locked.
        password_hash = make_password(form.cleaned_data["password"])
        form = SignupForm(
            request.POST
        )  # looks again, when nobody else can sign up at the same moment
        user = None
        with transaction.atomic():
            if form.is_valid():
                user = User.objects.sign_up(
                    form.cleaned_data["name"], form.cleaned_data["email"], password_hash
                )
                note(Entry.RIGHTS, user, say("Made an account"))
        if user:
            signing.enter(request, user)
            return redirect("projects")
    return signup_page(request, form)


def signup_page(request, form=None, backup_form=None):
    form, backup_form = form or SignupForm(), backup_form or BackupForm()
    reasons = form.reasons() + backup_form.reasons()
    return render(
        request,
        "people/signup.html",
        {
            "form": form,
            "backup_form": backup_form,
            "reasons": reasons,
            "first": not User.objects.exists(),
        },
        status=422 if reasons else 200,
    )


@login_not_required
def login(request):
    form = LoginForm(request.POST or None)
    next_page = request.POST.get("next") or request.GET.get("next", "")
    if request.method == "POST" and form.is_valid():
        email, password = form.cleaned_data["email"].lower(), form.cleaned_data["password"]
        user, reason = signing.why_refused(email, password)
        if user:
            if signing.first_step_done(request, user, next_page):
                return redirect(page_after(user, next_page))
            return redirect("login-code")
        form.add_error(None, reason)
    return render(
        request,
        "people/login.html",
        {
            "form": form,
            "reasons": form.reasons(),
            "next": next_page,
            "first": not User.objects.exists(),
        },
        status=422 if form.errors else 200,
    )


@login_not_required
@require_POST
def logout(request):
    auth.logout(request)
    return redirect("login")


@require_safe
def people(request):
    require_admin(request.user)
    with transaction.atomic():
        note(Entry.PERSONAL, request.user, say("Looked at the list of all people"))
    return people_page(request)


def people_page(request, reasons=(), typed=None):
    """typed: {number of the person: the entries about their hours or holidays that were refused}"""
    found = list(User.objects.staff().prefetch_related("week_hours"))
    today = timezone.localdate()
    years = years_of(found, [today.year])
    for person in found:
        settings = list(person.week_hours.all())  # the earliest first
        valid = [setting for setting in settings if setting.valid_from <= today]
        now = (valid or [None])[-1]
        person.settings = [(setting, setting == now) for setting in settings]
        person.typed = {
            "week_hours": now.time if now else "",
            "holidays_per_year": shortest(person.holidays),
            **(typed or {}).get(person.pk, {}),
        }
        person.year = years[person.pk, today.year]
    return render(
        request,
        "people/people.html",
        {
            "people": found,
            "clients": User.objects.filter(kind=Kind.CLIENT).prefetch_related("access__project"),
            "reasons": reasons,
            "for_managers": SignInRules.now().second_step_for_managers,
            "link": request.session.pop(LINK, None),
        },
        status=422 if reasons else 200,
    )


@require_POST
def demand_second_step(request):
    """Called by the checkbox"""
    require_admin(request.user)
    wanted = request.POST.get("demand-second-step") == "1"
    with transaction.atomic():
        rules = SignInRules.now()
        if rules.second_step_for_managers != wanted:
            rules.second_step_for_managers = wanted
            rules.save()
            text = (
                say("Managers need the second step now")
                if wanted
                else say("Managers don't need the second step any more")
            )
            note(Entry.SETTINGS, request.user, text)
    return HttpResponse(status=204)


@require_POST
def stop_second_step(request, pk):
    """For somebody who has lost the phone"""
    require_admin(request.user)
    with transaction.atomic():
        person = get_object_or_404(User.objects.with_account(), pk=pk)
        if person.second_step:
            second_step.switch_off(person)
            note(
                Entry.RIGHTS,
                request.user,
                say("Switched off the second step of {person}", person=person),
            )
    messages.success(request, say("The second step of {name} is switched off.", name=person.name))
    return redirect("people")


@require_POST
def password_link(request, pk):
    require_admin(request.user)
    with transaction.atomic():
        person = get_object_or_404(User.objects.with_account(), pk=pk)
        secret = signing.new_link(person)
        note(
            Entry.RIGHTS,
            request.user,
            say("Made a link for a new password of {person}", person=person),
        )
    # It is shown once, on the page that comes now.
    request.session[LINK] = {
        "name": person.name,
        "address": request.build_absolute_uri(reverse("new-password", args=[secret])),
    }
    return redirect("people")


@require_POST
def set_locked(request, pk):
    """Called by the checkbox on the page "people"; answers with the reason of a refusal."""
    require_admin(request.user)
    with transaction.atomic():
        person = get_object_or_404(User.objects.with_account(), pk=pk)
        locked = request.POST.get("locked") == "1"
        if locked and person.is_admin:
            return HttpResponse(
                say("The administrator can't be locked."), status=422, content_type="text/plain"
            )
        if locked != person.locked:
            person.set_locked(locked)
            text = (
                say("Locked {person}", person=person)
                if locked
                else say("Unlocked {person}", person=person)
            )
            note(Entry.RIGHTS, request.user, text)
    return HttpResponse(status=204)
