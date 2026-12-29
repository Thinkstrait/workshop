from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from people.views import require_admin
from projects.access import visible_projects
from workshop.says import later as text
from workshop.says import say, word

from .access import mark_read, visible_messages
from .daily import run
from .forms import (
    AS_USUAL,
    REASONS,
    YES,
    DayForm,
    FilterForm,
    LaterForm,
    MuteForm,
    ProjectReasonForm,
    StandInForm,
)
from .models import Message, Mute, Reason, StandIn, Wanted
from .shown import rows_of

ON_A_PAGE = 100


# The inbox


@require_safe
def inbox(request):
    return _inbox_page(request, request.GET)


def _inbox_page(request, data, reasons=()):
    """data: what stands in the address of the inbox"""
    found = visible_messages(request.user)
    count = found.count()
    form = FilterForm(data, user=request.user)
    if form.is_valid():
        values = form.cleaned_data
        if values["filter_project"]:
            found = found.filter(project=values["filter_project"])
        if values["filter_reason"]:
            found = found.filter(reason=values["filter_reason"])
        if values["unread_only"]:
            found = found.filter(read_at=None)
    reasons = [*reasons, *form.reasons()]
    page = Paginator(found, ON_A_PAGE).get_page(data.get("page"))
    entries = data.copy()
    entries.pop("page", None)
    return render(
        request,
        "inbox/inbox.html",
        {
            "form": form,
            "page": page,
            "rows": rows_of(page.object_list),
            "any": count > 0,
            "query": data.urlencode(),
            "pages": f"{entries.urlencode()}&" if entries else "",
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def _back(request):
    query = QueryDict(request.POST.get("query", ""))
    return redirect("/inbox" + (f"?{query.urlencode()}" if query else ""))


def _own(request, pk):
    return get_object_or_404(visible_messages(request.user), pk=pk)


@require_safe
def open_message(request, pk):
    """To what the message is about. With that it is read."""
    message = _own(request, pk)
    mark_read(Message.objects.filter(pk=pk))
    return redirect(rows_of(Message.objects.filter(pk=message.pk))[0].address)


@require_POST
def read(request, pk):
    mark_read(Message.objects.filter(pk=_own(request, pk).pk))
    return _back(request)


@require_POST
def read_all(request):
    mark_read(Message.objects.filter(user=request.user))
    return _back(request)


@require_POST
def later(request, pk):
    form = LaterForm(request.POST)
    with transaction.atomic():
        message = _own(request, pk)
        if form.is_valid():
            day = form.cleaned_data["later_day"]
            if day <= timezone.localdate():
                form.add_error("later_day", say("Remind me on: choose a day after today."))
            else:
                message.later_day = day
                message.save(update_fields=["later_day"])
    if form.errors:
        return _inbox_page(request, QueryDict(request.POST.get("query", "")), form.reasons())
    messages.success(request, say("The message comes back on {day}.", day=day))
    return _back(request)


# What somebody wants to hear of

EXPLAINED = {
    Reason.MENTIONED: text("somebody writes @ and your name; also comes from muted projects"),
    Reason.GIVEN: text("you are the person who has a task now"),
    Reason.WATCHED: text(
        "status, days, person or priority of a task that you watch, and comments on it"
    ),
    Reason.LATE: text("the last day of your task is over"),
    Reason.DUE_TOMORROW: text("one day before the last day of your task"),
    Reason.WAITING: text("hours to approve, a document to check, minutes of a meeting with you"),
    Reason.NEW_PROJECT: text("somebody makes you a member"),
    Reason.SUMMARY: text("once a week for each project that you manage"),
    Reason.REPORT: text("a table that somebody has sent to you on certain days"),
}


@require_safe
def settings(request):
    return _settings_page(request)


def _settings_page(request, **more):
    user = request.user
    general = dict(Wanted.objects.filter(user=user, project=None).values_list("reason", "wanted"))
    visible, today = visible_projects(user), timezone.localdate()
    now = StandIn.objects.filter(user=user).select_related("person").first()
    forms = {
        "project_form": ProjectReasonForm(user=user),
        "mute_form": MuteForm(user=user),
        "stand_in_form": StandInForm(user=user, now=now),
    } | more
    reasons = [reason for form in more.values() for reason in form.reasons()]
    return render(
        request,
        "inbox/settings.html",
        {
            "rows": [
                (Reason(reason), EXPLAINED[reason], general.get(reason, True))
                for reason, _ in REASONS
            ],
            "own": Wanted.objects.filter(user=user, project__in=visible).select_related("project"),
            "muted": Mute.objects.filter(
                user=user, project__in=visible, until__gte=today
            ).select_related("project"),
            "stand_in": now,
            "stands_in_for": user.stands_in_for.filter(last__gte=today)
            .select_related("user")
            .order_by("first"),
            "today": today,
            "reasons": reasons,
            **forms,
        },
        status=422 if reasons else 200,
    )


@require_POST
def set_wanted(request, name):
    """Called by the checkboxes"""
    if name not in Reason.__members__ or Reason[name] not in EXPLAINED:
        raise Http404
    Wanted.objects.update_or_create(
        user=request.user,
        project=None,
        reason=Reason[name],
        defaults={"wanted": request.POST.get("wanted") == "1"},
    )
    return HttpResponse(status=204)


def save_project(request):
    if request.method != "POST":
        return redirect("inbox-settings")
    form = ProjectReasonForm(request.POST, user=request.user)
    if not form.is_valid():
        return _settings_page(request, project_form=form)
    values = form.cleaned_data
    project, reason, wanted = (
        values[name] for name in ("project", "project_reason", "project_wanted")
    )
    about = {"user": request.user, "project": project, "reason": reason}
    if wanted == AS_USUAL:
        Wanted.objects.filter(**about).delete()
    else:
        Wanted.objects.update_or_create(**about, defaults={"wanted": wanted == YES})
    messages.success(
        request,
        say(
            "Messages from {key}, “{reason}”: {wanted}.",
            key=project.key,
            reason=word(reason),
            wanted=word(wanted),
        ),
    )
    return redirect("inbox-settings")


def mute(request):
    if request.method != "POST":
        return redirect("inbox-settings")
    form = MuteForm(request.POST, user=request.user)
    if not form.is_valid():
        return _settings_page(request, mute_form=form)
    project, until = form.cleaned_data["mute_project"], form.cleaned_data["mute_until"]
    Mute.objects.update_or_create(user=request.user, project=project, defaults={"until": until})
    over = until < timezone.localdate()
    text = (
        say("isn't muted, because that day is over")
        if over
        else say("is muted until {until}", until=until)
    )
    messages.success(request, f"{project.key} {text}.")
    return redirect("inbox-settings")


@require_POST
def unmute(request, pk):
    Mute.objects.filter(user=request.user, pk=pk).delete()
    return redirect("inbox-settings")


def save_stand_in(request):
    if request.method != "POST":
        return redirect("inbox-settings")
    form = StandInForm(request.POST, user=request.user)
    if not form.is_valid():
        return _settings_page(request, stand_in_form=form)
    values = form.cleaned_data
    if values["stand_in"]:
        StandIn.objects.update_or_create(
            user=request.user,
            defaults={
                "person": values["stand_in"],
                "first": values["from"],
                "last": values["to"],
            },
        )
        text = say(
            "{name} stands in for you from {from_} to {to}.",
            name=values["stand_in"].name,
            from_=values["from"],
            to=values["to"],
        )
    else:
        StandIn.objects.filter(user=request.user).delete()
        text = say("Nobody stands in for you.")
    messages.success(request, text)
    return redirect("inbox-settings")


# The daily work


def daily(request):
    """By hand, for one day. Without one it only shows the form."""
    require_admin(request.user)
    form = DayForm(request.GET if "day" in request.GET else None)
    done = None
    if form.is_valid():
        with transaction.atomic():
            done = run(form.cleaned_data["day"])
    return render(
        request,
        "inbox/daily.html",
        {"form": form, "done": done, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )
