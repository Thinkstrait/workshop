from django.utils.functional import SimpleLazyObject

from .models import Notice


def notices(request):
    """Those that stand on top of every page, the newest first"""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {
        "notices": SimpleLazyObject(
            lambda: list(Notice.objects.waiting_for(user).select_related("project"))
        ),
        # Back to where the person is. What was sent has no page to go back to.
        "here_again": request.get_full_path() if request.method == "GET" else "/",
    }
