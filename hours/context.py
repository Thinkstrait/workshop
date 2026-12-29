from django.utils import timezone
from django.utils.functional import SimpleLazyObject

from projects.access import visible_projects

from .clock import clock_of


def clock(request):
    """The running clock of the person, for the bar on top of every page."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {}

    def find():
        running = clock_of(user)
        if running:
            running.seconds = max(int((timezone.now() - running.started_at).total_seconds()), 0)
            running.sees_task = visible_projects(user).filter(pk=running.task.project_id).exists()
            # Back to where the person is. What was sent has no page to go back to.
            running.next = (
                request.get_full_path() if request.method == "GET" else f"/t/{running.task_id}"
            )
        return running

    return {"clock": SimpleLazyObject(find)}
