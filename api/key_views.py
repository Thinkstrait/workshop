"""The pages on which people make and withdraw their keys"""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from people.views import require_admin
from projects.access import visible_projects
from workshop.says import say

from . import usage
from .forms import KeyForm
from .models import Key


def _rows(keys, user):
    keys = list(keys.select_related("owner").prefetch_related("projects"))
    seen = set(visible_projects(user).values_list("pk", flat=True))
    for key in keys:
        key.used = usage.last_used(key)
        projects = key.projects.all()
        key.where = [project.key for project in projects if project.pk in seen]
    return keys


def keys(request):
    form, text = KeyForm(request.POST or None, user=request.user), None
    if request.method == "POST" and form.is_valid():
        # The text is only in this answer. A message for the next page would be kept in our files.
        _, text = Key.make(owner=request.user, **form.cleaned_data)
        form = KeyForm(user=request.user)
    return render(
        request,
        "api/keys.html",
        {
            "form": form,
            "text": text,
            "keys": _rows(request.user.keys.all(), request.user),
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_safe
def all_keys(request):
    require_admin(request.user)
    return render(request, "api/all_keys.html", {"keys": _rows(Key.objects.all(), request.user)})


@require_POST
def withdraw(request, pk):
    key = get_object_or_404(request.user.keys, pk=pk)
    return _withdraw(request, key, "keys")


@require_POST
def withdraw_any(request, pk):
    require_admin(request.user)
    return _withdraw(request, get_object_or_404(Key, pk=pk), "all-keys")


def _withdraw(request, key, page):
    key.delete()
    usage.forget(key)
    messages.success(
        request, say("The key “{name}” is withdrawn. It doesn't work any more.", name=key.name)
    )
    return redirect(page)
