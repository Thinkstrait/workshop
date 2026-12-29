"""The page about one's own account, and everything about signing in after the password"""

from django.contrib import auth, messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.hashers import make_password
from django.contrib.sessions.models import Session
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST, require_safe

from protocol.book import note
from protocol.models import Kind as Entry
from workshop.says import say

from . import second_step, signing
from .forms import ChangePasswordForm, CodeForm, ConfirmForm, DeleteForm, NewPasswordForm
from .middleware import must_set_up
from .models import SignIn, User

NEW_SECRET = "new-second-step"  # in the session until it is confirmed with a code


def page_after(user, next_page):
    """Where somebody goes who has just signed in"""
    if user.is_client:
        return next_page if next_page == "/client" or next_page.startswith("/client/") else "client"
    return next_page if url_has_allowed_host_and_scheme(next_page, None) else "my-tasks"


# The second step after the password


@login_not_required
def login_code(request):
    user, next_page = signing.waiting_for(request)
    if user is None:
        request.session.pop(signing.WAITING, None)
        return redirect("login")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if reason := signing.why_wrong_code(user, form.cleaned_data["code"]):
            form.add_error("code", reason)
        else:
            del request.session[signing.WAITING]
            signing.enter(request, user)
            return redirect(page_after(user, next_page))
    return render(
        request, "people/login_code.html", {"form": form, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )  # fmt: skip


@login_not_required
def new_password(request, secret):
    """The link for somebody who has forgotten the password. Only opening it doesn't use it up."""
    link = signing.link_of(secret)
    if link is None:
        reason = say(
            "This link doesn't work any more: it can be used once, and for one day. Please ask the administrator for a new one."
        )
        return render(request, "people/link_gone.html", {"reasons": [reason]}, status=410)
    form = NewPasswordForm(request.POST or None, user=link.user)
    if request.method == "POST" and form.is_valid():
        password_hash = make_password(form.cleaned_data["new_password"])
        with transaction.atomic():
            link = signing.link_of(secret)  # somebody can have been quicker
            if link:
                signing.set_password(link.user, password_hash)
                note(Entry.RIGHTS, link.user, say("Chose a new password with a link"))
                messages.success(request, say("The new password is saved. Sign in with it now."))
                auth.logout(request)
                return redirect("login")
        return redirect("new-password", secret)
    return render(
        request, "people/new_password.html", {"form": form, "reasons": form.reasons(), "person": link.user},
        status=422 if form.errors else 200,
    )  # fmt: skip


# One's own account


def security_page(request, forms=None, reasons=None):
    """forms: those that were refused, by their names in the template"""
    user, now = request.user, timezone.now()
    forms = {
        "password_form": ChangePasswordForm(user=user),
        "stop_form": ConfirmForm(),
        "delete_form": DeleteForm(),
    } | (forms or {})
    reasons = reasons or [reason for form in forms.values() for reason in form.reasons()]
    living = Session.objects.filter(expire_date__gt=now).values("pk")
    sign_ins = list(user.sign_ins.filter(session_key__in=living))
    for one in sign_ins:
        one.name = signing.browser_name(one.browser)
        one.here = one.session_key == request.session.session_key
    return render(
        request,
        "people/security.html",
        {
            **forms,
            "reasons": reasons,
            "sign_ins": sign_ins,
            "spare_codes": user.spare_codes.count(),
            "must_set_up": must_set_up(user),
            "locked_until": user.locked_until,
        },
        status=422 if reasons else 200,
    )


@require_safe
def security(request):
    return security_page(request)


def set_up(request):
    """The secret for the phone, and the first code from it"""
    if request.user.second_step:
        return redirect("security")
    if request.method == "POST" and "code" not in request.POST:
        request.session[NEW_SECRET] = second_step.new_secret()
        return redirect("set-up-second-step")
    secret = request.session.get(NEW_SECRET)
    if not secret:
        return redirect("security")
    form = CodeForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if number := second_step.number_of(secret, form.cleaned_data["code"]):
            with transaction.atomic():
                user = User.objects.get(pk=request.user.pk)
                if user.second_step:  # in another window
                    return redirect("security")
                codes = second_step.switch_on(user, secret, number)
                note(Entry.RIGHTS, user, say("Switched on the second step"))
            del request.session[NEW_SECRET]
            return render(request, "people/spare_codes.html", {"codes": codes})
        form.add_error(
            "code",
            say(
                "This code isn't right. Look at the clock of the phone, too: it has to be set automatically."
            ),
        )
    return render(
        request,
        "people/set_up.html",
        {
            "form": form,
            "reasons": form.reasons(),
            "secret": secret,
            "qr": second_step.picture_of(secret, request.user),
        },
        status=422 if form.errors else 200,
    )


def confirmed(user, form, name):
    """Checks the password in a form. The reason comes into the form if it is wrong."""
    if not form.is_valid():
        return False
    if reason := signing.why_not_confirmed(user, form.cleaned_data[name]):
        form.add_error(name, reason)
    return not form.errors


@require_POST
def stop_second_step(request):
    form = ConfirmForm(request.POST)
    if not confirmed(request.user, form, "password"):
        return security_page(request, {"stop_form": form})
    with transaction.atomic():
        user = User.objects.get(pk=request.user.pk)
        second_step.switch_off(user)
        note(Entry.RIGHTS, user, say("Switched off the second step"))
    messages.success(request, say("The second step is switched off."))
    return redirect("security")


@require_POST
def change_password(request):
    form = ChangePasswordForm(request.POST, user=request.user)
    if not confirmed(request.user, form, "old_password"):
        return security_page(request, {"password_form": form})
    password_hash = make_password(form.cleaned_data["new_password"])
    with transaction.atomic():
        user = User.objects.get(pk=request.user.pk)
        signing.set_password(user, password_hash)
        note(Entry.RIGHTS, user, say("Changed the own password"))
        # This browser stays signed in, with a new session.
        request.session.flush()
        auth.login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    messages.success(request, say("The new password is saved. You are signed out everywhere else."))
    return redirect("security")


@require_POST
def end_session(request, pk):
    found = get_object_or_404(SignIn, pk=pk, user=request.user)
    if found.session_key == request.session.session_key:
        auth.logout(request)
        return redirect("login")
    with transaction.atomic():
        SignIn.end(SignIn.objects.filter(pk=pk))
    return redirect("security")
