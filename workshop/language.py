"""Which language a page has. An account keeps what its owner has chosen, so it is the same on every
computer. Before signing in, and for whoever has never chosen, the language of the browser decides."""

import inspect
import re

from django.contrib.auth.decorators import login_not_required
from django.shortcuts import redirect
from django.urls import Resolver404, resolve
from django.utils import translation
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .says import LANGUAGES, is_german

CHOSEN = "language"  # in the session of somebody who isn't signed in yet
SCREEN = re.compile("/screen/")


def of_browser(request):
    """English, unless the browser likes German better"""
    wanted = []
    for part in request.headers.get("Accept-Language", "").lower().split(",")[:50]:
        name, _, weight = part.partition(";")
        match = re.fullmatch(r"\s*q\s*=\s*([01](?:\.\d*)?)\s*", weight)
        code = name.strip().split("-")[0]
        if code in LANGUAGES:
            wanted.append((float(match[1]) if match else 1.0, code))
    best = max(wanted, key=lambda one: one[0], default=(0, "en"))
    return best[1] if best[0] else "en"


def language_of(request):
    if request.path_info.startswith("/api/"):
        return "en"
    if SCREEN.match(request.path_info):  # fetches itself again without a session, see screen.js
        asked = request.GET.get("language")
        return asked if asked in LANGUAGES else of_browser(request)
    if request.user.is_authenticated:
        return request.user.language or of_browser(request)
    chosen = request.session.get(CHOSEN)
    return chosen if chosen in LANGUAGES else of_browser(request)


class Language:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with translation.override(language_of(request)):
            response = self.get_response(request)
            if is_german() and not response.streaming:
                _former_members(response)
        response.headers.setdefault("Content-Language", "en")
        return response


# Whoever has left is called like this in the database, also inside of texts, see privacy.leaving.
FORMER = re.compile(rb"\b(former member|removed person)\b")
GERMAN = {b"former member": b"ehemaliges Mitglied", b"removed person": b"entfernte Person"}
# Not in what is sent back again when somebody saves a form
SHOWN = re.compile(
    rb"<(textarea|script|style)\b.*?</\1>|<!--.*?-->|<[^>]*>|[^<]+", re.DOTALL | re.IGNORECASE
)
SHOWN_ATTRIBUTE = re.compile(rb"(?<=\s)(?:title|aria-label|alt|data-confirm)=\"[^\"]*\"")


def _former_members(response):
    """Shows their name in German"""
    if not any(name in response.content for name in GERMAN):
        return
    translate = lambda text: FORMER.sub(lambda match: GERMAN[match[1]], text)

    def piece(match):
        text = match[0]
        if match[1]:
            return text
        if text.startswith(b"<"):
            return SHOWN_ATTRIBUTE.sub(lambda one: translate(one[0]), text)
        return translate(text)

    kind = response.get("Content-Type", "")
    if kind.startswith("text/html"):
        response.content = SHOWN.sub(piece, response.content)
    elif kind.startswith("text/plain"):
        response.content = translate(response.content)


def take_over(sender, request, user, **kwargs):
    """What somebody has chosen on the page for signing in goes along into the account."""
    chosen = request.session.pop(CHOSEN, None)
    if chosen in LANGUAGES and chosen != user.language:
        user.language = chosen
        user.save(update_fields=["language"])


@csrf_exempt  # also pages without a form have the choice, and nobody can do harm with it
@login_not_required
@require_POST
def choose(request):
    chosen = request.POST.get("language")
    page = request.POST.get("next", "")
    came_from = _came_from(request)
    if came_from.partition("?")[0] == page:
        page = came_from  # with what stands behind the question mark
    page = _page_to_show(page)
    if chosen in LANGUAGES:
        if SCREEN.match(page):
            return redirect(f"{page.partition('?')[0]}?language={chosen}")
        if request.user.is_authenticated:
            request.user.language = chosen
            request.user.save(update_fields=["language"])
        else:
            request.session[CHOSEN] = chosen
    return redirect(page)


def _page_to_show(page):
    """Where the choice was made, if it is a page that can be opened again"""
    if not url_has_allowed_host_and_scheme(page, None) or not page.startswith("/"):
        return "/"
    try:
        view = resolve(page.partition("?")[0].partition("#")[0]).func
    except Resolver404:
        return page  # says the same in the other language
    return page if _can_be_opened(view) else "/"


def _can_be_opened(view):
    """False for what only takes forms. The decorators of Django keep their list to themselves."""
    while view:
        names = getattr(getattr(view, "__code__", None), "co_freevars", ())
        if "request_method_list" in names:
            methods = inspect.getclosurevars(view).nonlocals["request_method_list"]
            return "GET" in methods
        view = getattr(view, "__wrapped__", None)
    return True


def here(request):
    """The address of the page that is shown, for coming back to it. What stands behind the question
    mark is left out, it could be the name of something that this person must not know about."""
    if request is None:
        return "/"
    if request.method in ("GET", "HEAD"):
        return request.path
    return _came_from(request) or request.path


def _came_from(request):
    """The page before this one, if it was one of ours"""
    address = request.headers.get("Referer", "")
    start = f"{request.scheme}://{request.get_host()}/"
    return address[len(start) - 1 :] if address.startswith(start) else ""
