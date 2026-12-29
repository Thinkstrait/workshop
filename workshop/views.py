from django.contrib.auth.decorators import login_not_required
from django.shortcuts import redirect, render

from .says import say


@login_not_required
def home(request):
    if not request.user.is_authenticated:
        return redirect("login")
    return redirect("client" if request.user.is_client else "my-tasks")


def refuse(request, reason, status):
    return render(request, "refused.html", {"reasons": [reason]}, status=status)


@login_not_required
def not_found(request, exception=None):
    return refuse(request, say("This page doesn't exist, or you can't see it."), 404)


@login_not_required
def forbidden(request, exception=None):
    return refuse(request, str(exception or "") or say("You can't do that."), 403)


@login_not_required
def bad_request(request, exception=None):
    return refuse(request, say("The server couldn't understand this request."), 400)


@login_not_required
def csrf_failure(request, reason=""):
    return refuse(
        request,
        say("This page is out of date. Go back, load it again and repeat what you did."),
        403,
    )
