from django.core.exceptions import PermissionDenied

from .access import ARCHIVED, visible_projects
from .models import Project

# The beginning of an address: how to find the project that it is about. The name of what stands
# behind it, as in workshop.urls, and what that is in Project.
ABOUT = {
    "p/<str:key>": ("key", "key__iexact"),
    "t/<int:number>": ("number", "tasks"),
    "d/<int:number>": ("number", "documents"),
    "m/<int:pk>": ("pk", "milestones"),
    "meeting/<int:pk>": ("pk", "meetings"),
}


class ArchiveIsClosed:
    """Nothing is sent to a page of a project in the archive. projects.access says the same to
    whoever asks for somebody's rights; this is for all that has nothing to do with rights, like
    watching a task or an answer to an invitation, also when something is added later."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        if request.method in ("GET", "HEAD", "OPTIONS") or not request.user.is_authenticated:
            return
        route = "/".join(request.resolver_match.route.split("/")[:2])
        name, lookup = ABOUT.get(route, (None, None))
        if name is None:
            return
        about = Project.objects.exclude(archived_at=None).filter(**{lookup: kwargs[name]})
        # Whoever can't see the project gets the same answer as if there were none.
        if visible_projects(request.user).filter(pk__in=about.values("pk")).exists():
            raise PermissionDenied(ARCHIVED)
