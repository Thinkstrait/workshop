"""Which meetings somebody sees. What they can do in them is decided by projects.access: whoever
sees the project reads its meetings, managers and workers make them and write the minutes."""

from django.shortcuts import get_object_or_404

from projects.access import rights_in, visible_projects

from .models import Meeting


def visible_meetings(user):
    return Meeting.objects.filter(project__in=visible_projects(user))


def open_meeting(user, pk):
    """The meeting and the rights in its project. A hidden one looks like one that isn't there."""
    found = visible_meetings(user).select_related("project", "series", "writer")
    meeting = get_object_or_404(found, pk=pk)
    return meeting, rights_in(user, meeting.project)
