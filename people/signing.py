"""Signing in and what protects it: counting wrong tries, the second step, links for a forgotten
password, and in which browsers somebody is signed in.

Hashing a password is slow on purpose, so it never happens inside a transaction: that would hold up
everybody else who wants to save something."""

import hashlib
import time
from datetime import timedelta
from secrets import token_urlsafe

from django.contrib import auth
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone

from inbox.tell import tell_owner
from protocol.book import note
from protocol.models import Kind as Entry
from workshop.says import say

from . import second_step
from .models import PasswordLink, SignIn, User

TRIES = 5
LOCKED_FOR = timedelta(minutes=15)
LINK_WORKS = timedelta(days=1)
HALF_WAY = 10 * 60  # seconds that there are for the second step
WAITING = "second-step"  # in the session of somebody who has only done the first one


# Wrong tries


def locked_reason(user):
    if user.locked_until and user.locked_until > timezone.now():
        return say(
            "This account is locked until {until}, because there were {TRIES} wrong tries in a row.",
            until=user.locked_until, TRIES=TRIES,
        )  # fmt: skip
    return ""


def _fresh(user):
    """As it is in the database now. Inside a transaction nobody else can change it any more."""
    return User.objects.get(pk=user.pk)


def _count_wrong_try(user, reason, message):
    """message: for the protocol"""
    if locked := locked_reason(user):
        note(Entry.FAILED, user, say("Another try while the account was locked"))
        return locked
    note(Entry.FAILED, user, message)
    user.wrong_tries += 1
    if user.wrong_tries >= TRIES:
        user.wrong_tries, user.locked_until = 0, timezone.now() + LOCKED_FOR
        reason = locked_reason(user)
        tell_owner(
            user,
            say(
                "There were {TRIES} wrong tries in a row, so your account is locked until {until}. If that wasn't you, choose a new password then.",
                TRIES=TRIES, until=user.locked_until,
            ),
        )  # fmt: skip
        note(
            Entry.FAILED,
            user,
            say("The account is locked for {minutes} minutes.", minutes=LOCKED_FOR.seconds // 60),
        )
    user.save(update_fields=["wrong_tries", "locked_until"])
    return reason


def _forget_wrong_tries(user):
    if user.wrong_tries or user.locked_until:
        user.wrong_tries, user.locked_until = 0, None
        user.save(update_fields=["wrong_tries", "locked_until"])


def why_wrong(user, password, message):
    """Checks a password. Returns the reason if it isn't accepted, "" if it is. message: for the
    protocol, what the password was for"""
    right = not locked_reason(user) and user.check_password(password)
    with transaction.atomic():
        user = _fresh(user)
        if right and not locked_reason(user):
            return ""
        return _count_wrong_try(user, say("The password is wrong."), message)


def why_not_confirmed(user, password):
    """The same for somebody who is signed in and confirms something with the password"""
    reason = why_wrong(user, password, say("Wrong password to confirm something"))
    if not reason:
        with transaction.atomic():
            _forget_wrong_tries(_fresh(user))
    return reason


# The first step


def why_refused(email, password):
    """Returns (user, "") or (None, reason)."""
    user = User.objects.filter(email=email).first()
    failed = say("Wrong password when signing in")
    unknown = say("The e-mail address or the password is wrong.")
    if user is None:
        make_password(password)  # takes as long as looking at a password
        with transaction.atomic():
            note(
                Entry.FAILED, None, say("Somebody wanted to sign in with an unknown e-mail address")
            )
        return None, unknown
    if reason := why_wrong(user, password, failed):
        return None, reason if locked_reason(_fresh(user)) else unknown
    if not user.is_active:  # only somebody who knows the password learns that
        with transaction.atomic():
            note(Entry.FAILED, user, say("Wanted to sign in, but is locked by the administrator"))
        return None, say("This account is locked. Please ask the administrator.")
    return user, ""


def first_step_done(request, user, next_page):
    """Signs somebody in, or remembers that only the second step is missing. Returns whether they are in."""
    if not user.second_step:
        enter(request, user)
        return True
    request.session.cycle_key()
    request.session[WAITING] = {
        "user": user.pk,
        "since": time.time(),
        "round": user.get_session_auth_hash(),
        "next": next_page,
    }
    return False


def enter(request, user):
    with transaction.atomic():
        _forget_wrong_tries(_fresh(user))
        auth.login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        note(Entry.SIGNED_IN, user, say("Signed in"))


# The second step


def waiting_for(request):
    """(user, where they wanted to go) if only the second step is missing"""
    found = request.session.get(WAITING)
    if not found or time.time() - found["since"] > HALF_WAY:
        return None, ""
    user = User.objects.filter(pk=found["user"], is_active=True).first()
    if not user or not user.second_step or user.get_session_auth_hash() != found["round"]:
        return None, ""  # it was switched off, or there is another password by now
    return user, found["next"]


def why_wrong_code(user, typed):
    """Returns "" if the code is right. Then it is used up."""
    with transaction.atomic():
        user = _fresh(user)
        failed = say("Wrong code in the second step")
        if locked := locked_reason(user):
            note(Entry.FAILED, user, failed)
            return locked
        if second_step.use(user, typed):
            return ""
        return _count_wrong_try(user, say("This code is wrong, or it was used already."), failed)


# Passwords


def set_password(user, password_hash):
    """Everybody who is signed in with the old one is out. Call it inside a transaction."""
    user.password = password_hash
    user.wrong_tries, user.locked_until = 0, None
    user.save(update_fields=["password", "wrong_tries", "locked_until"])
    PasswordLink.objects.filter(user=user).delete()
    SignIn.end(user.sign_ins.all())


def _digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def new_link(user):
    """Returns its secret. An older link doesn't work any more."""
    secret = token_urlsafe(32)
    PasswordLink.objects.update_or_create(
        user=user, defaults={"digest": _digest(secret), "until": timezone.now() + LINK_WORKS}
    )
    return secret


def link_of(secret):
    found = PasswordLink.objects.select_related("user").filter(digest=_digest(secret))
    return found.filter(until__gt=timezone.now()).exclude(user__left_at__isnull=False).first()


# Where somebody is signed in

SAVE_AGAIN = timedelta(minutes=1)


def remember(sender, request, user, **kwargs):
    """Called when somebody has signed in"""
    if not request.session.session_key:
        request.session.save()
    SignIn.objects.update_or_create(
        session_key=request.session.session_key,
        defaults={"user": user, "browser": request.headers.get("User-Agent", "")[:300]},
    )


def forget(sender, request, user, **kwargs):
    """Called when somebody signs out"""
    SignIn.objects.filter(session_key=request.session.session_key).delete()


def used_now(request):
    """Remembers when a browser was last used, to the minute"""
    now = timezone.now()
    SignIn.objects.filter(
        session_key=request.session.session_key, last_used__lt=now - SAVE_AGAIN
    ).update(last_used=now)


def browser_name(text):
    """Something that people recognise, like "Firefox, Windows". Browsers also claim to be others, so
    the order counts."""
    programs = [("Edg", "Edge"), ("OPR/", "Opera"), ("SamsungBrowser", "Samsung Internet"),
                ("Firefox", "Firefox"), ("FxiOS", "Firefox"), ("Chrome", "Chrome"),
                ("CriOS", "Chrome"), ("Safari", "Safari"), ("curl", "curl")]  # fmt: skip
    systems = [("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
               ("Windows", "Windows"), ("Mac OS X", "Mac"), ("Linux", "Linux")]  # fmt: skip
    found = [
        next((name for sign, name in names if sign in text), None) for names in (programs, systems)
    ]
    return ", ".join(filter(None, found)) or text[:60] or say("unknown")
