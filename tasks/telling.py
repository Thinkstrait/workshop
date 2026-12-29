"""What people read on the next page after something was changed"""

from django.contrib import messages

from things.models import Reservation
from workshop.says import say

from .models import Task
from .services import Warn, names_of, to_check_text


def tell_notes(request, notes):
    for note in notes:
        if isinstance(note, Warn):
            # The tag is also the data-testid of the message.
            messages.warning(request, note, extra_tags="warning")
        else:
            messages.info(request, note)


def tell_moved(request, moved):
    """moved: the numbers of tasks that moved without anybody having asked for it"""
    if not moved:
        return
    names = names_of(sorted(moved), request.user)
    messages.info(request, say("Moved, because of what they follow: {names}.", names=names))
    seen = Task.objects.visible_to(request.user).filter(pk__in=moved)
    stuck = Reservation.objects.filter(to_check=True, task__in=seen).select_related("task", "thing")
    tell_notes(request, [to_check_text(one) for one in stuck])
