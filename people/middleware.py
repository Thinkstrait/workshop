from django.shortcuts import redirect

from projects.models import Member, Role
from protocol.book import acting

from .models import SignInRules
from .signing import used_now

# The beginnings of the addresses that somebody can open who still has to set up the second step
OPEN = ("security", "language", "login", "logout", "static")


def must_set_up(user):
    """Whether the administrator demands the second step from this person, who doesn't have it yet"""
    if (
        not user.is_authenticated
        or user.second_step
        or not SignInRules.now().second_step_for_managers
    ):
        return False
    return Member.objects.filter(user=user, role=Role.MANAGER, project__archived_at=None).exists()


class SignedIn:
    """Remembers in which browsers somebody is, and leads managers to the second step if they need it."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        with_key = request.path_info.startswith("/api/")  # another program, see api.middleware
        if request.user.is_authenticated:
            acting.set(request.user)
        if request.user.is_authenticated and not with_key:
            used_now(request)
            if request.path_info.split("/")[1] not in OPEN and must_set_up(request.user):
                return redirect("security")
        return self.get_response(request)
