from django.utils.functional import SimpleLazyObject

from projects.access import manages_any


def money(request):
    """Whether the heading of the pages has the link to those about money."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}
    return {"sees_money": SimpleLazyObject(lambda: manages_any(user))}
