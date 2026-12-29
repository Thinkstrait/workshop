from django.utils.functional import SimpleLazyObject

from .access import visible_messages


def inbox(request):
    """The number of unread messages, on every page"""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {
        "unread_count": SimpleLazyObject(
            lambda: visible_messages(user).filter(read_at=None).count()
        )
    }
