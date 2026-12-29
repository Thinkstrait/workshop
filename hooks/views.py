from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from projects.access import managed_projects, require_manager
from workshop.says import say, word

from .forms import HookForm
from .models import Event, Hook, Sent

PAGE = 50


def _hooks_of(user):
    """Those of the projects that the person manages, whoever has made them"""
    require_manager(user)
    if user.is_admin:
        return Hook.objects.all()
    return Hook.objects.filter(Q(project__in=managed_projects(user)) | Q(owner=user))


def hooks(request):
    found = _hooks_of(request.user)
    form, made = HookForm(request.POST or None, user=request.user), None
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        made = Hook.objects.create(
            owner=request.user,
            address=values["address"],
            project=values["hook_project"],
            events=[event.value for event in Event if event in values["event"]],
        )
        form = HookForm(user=request.user)
    return render(
        request,
        "hooks/hooks.html",
        {
            "form": form,
            "made": made,
            "hooks": found.select_related("owner", "project"),
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_POST
@transaction.atomic
def switch(request, pk):
    hook = get_object_or_404(_hooks_of(request.user), pk=pk)
    hook.is_on, hook.failures = not hook.is_on, 0
    hook.save(update_fields=["is_on", "failures"])
    if hook.is_on:  # the pauses were for a receiver that was out of order
        hook.sent.filter(state=Sent.State.WAITING).update(next_at=timezone.now())
    messages.success(
        request,
        say("The hook to {address} is {state} now.", address=hook.address, state=word(hook.state)),
    )
    return redirect("hooks")


@require_POST
@transaction.atomic
def remove(request, pk):
    hook = get_object_or_404(_hooks_of(request.user), pk=pk)
    hook.delete()
    messages.success(request, say("The hook to {address} is removed.", address=hook.address))
    return redirect("hooks")


@require_safe
def sent(request, pk):
    hook = get_object_or_404(_hooks_of(request.user).select_related("project"), pk=pk)
    page = Paginator(hook.sent.exclude(body=""), PAGE).get_page(request.GET.get("page"))
    return render(request, "hooks/sent.html", {"hook": hook, "page": page})


@require_POST
@transaction.atomic
def send_again(request, pk, row):
    """The same message once more, with its old text. It isn't sent from here: the list shows the
    answer as soon as there is one."""
    hook = get_object_or_404(_hooks_of(request.user), pk=pk)
    found = get_object_or_404(hook.sent.exclude(body=""), pk=row)
    found.state, found.attempts, found.next_at = Sent.State.WAITING, 0, timezone.now()
    found.by_hand = True
    found.save(update_fields=["state", "attempts", "next_at", "by_hand"])
    messages.success(request, say("It is being sent again. Load the page anew to see the answer."))
    page = request.GET.get("page", "")
    return redirect(f"/hooks/{pk}/sent" + (f"?page={page}" if page.isdigit() else ""))
