"""Who can see and do what. Every view and every list asks here, and nowhere else."""

from collections import defaultdict
from dataclasses import dataclass

from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404

from people.models import Team, User
from workshop.says import later, say

from .models import LISTED, WORKING_ROLES, Member, Project, Role

ARCHIVED = later("This project is in the archive, so nothing in it can be changed any more.")


@dataclass(frozen=True)
class Rights:
    """What a person can do in a project they can see. In the archive everybody still sees what
    they saw before (reads_all, reads_work), but nobody can do anything (manage, work)."""

    role: str | None
    is_admin: bool
    archived: bool = False

    @property
    def reads_all(self):
        """Also what is only for managers"""
        return self.is_admin or self.role == Role.MANAGER

    @property
    def reads_work(self):
        """Also what isn't ready yet, like drafts of documents"""
        return self.is_admin or self.role in WORKING_ROLES

    @property
    def manage(self):
        return self.reads_all and not self.archived

    @property
    def work(self):
        return self.reads_work and not self.archived

    def require_open(self):
        if self.archived:
            raise PermissionDenied(ARCHIVED)

    def require_reads_all(self):
        if not self.reads_all:
            raise PermissionDenied(say("Only a manager of this project can do that."))

    def require_manage(self):
        self.require_reads_all()
        self.require_open()

    def require_work(self):
        if not self.reads_work:
            raise PermissionDenied(say("Only managers and workers of this project can do that."))
        self.require_open()


# Which projects there are for a person. The first set says what they can open; whoever makes a list
# or a choice takes the second one.


def _reach(user, projects):
    """Somebody who comes with a key that is only for certain projects reaches no others."""
    return projects if user.limited_to is None else projects.filter(pk__in=user.limited_to)


def visible_projects(user):
    """All that the person can open, also templates and those in the archive"""
    if not user.is_staff:  # what a client sees is decided in clients.access, and is none of this
        return Project.objects.none()
    if user.is_admin:
        return _reach(user, Project.objects.all())
    own = Member.objects.filter(user=user).values("project")
    return _reach(user, Project.objects.filter(Q(public=True) | Q(pk__in=own)))


def listed_projects(user):
    """Those that are worked on: for lists and choices"""
    return visible_projects(user).filter(LISTED)


def reported_projects(user):
    """Those that are or were worked on, so with the archive: for searching and reports"""
    return visible_projects(user).filter(is_template=False)


def rights_in(user, project):
    if user.limited_to is not None and project.pk not in user.limited_to:
        return Rights(role=None, is_admin=False, archived=project.archived)
    member = Member.objects.filter(user=user, project=project).first()
    return Rights(role=member and member.role, is_admin=user.is_admin, archived=project.archived)


def own_projects(user):
    """Those that somebody means by "mine": where they are a member. The administrator can do
    everything in all projects without being one."""
    if user.is_admin:
        return _reach(user, Project.objects.all())
    own = Member.objects.filter(user=user).values("project")
    return _reach(user, Project.objects.filter(pk__in=own))


def managed_projects(user):
    """Where the person sees also what is only for managers."""
    if user.is_admin:
        return _reach(user, Project.objects.all())
    own = Member.objects.filter(user=user, role=Role.MANAGER).values("project")
    return _reach(user, Project.objects.filter(pk__in=own))


def manages_any(user):
    """Whether the pages for managers that are about all projects are for this person."""
    return user.is_admin or managed_projects(user).exists()


def require_manager(user):
    if not manages_any(user):
        raise PermissionDenied(say("Only managers can do that."))


def working_projects(user):
    """Where the person can make and change tasks."""
    found = _reach(user, Project.objects.filter(archived_at=None))
    if user.is_admin:
        return found
    own = Member.objects.filter(user=user, role__in=WORKING_ROLES).values("project")
    return found.filter(pk__in=own)


def people_who_see(project):
    """visible_projects the other way round: everybody who can sign in and sees the project"""
    people = User.objects.working()
    if project.public:
        return people
    return people.filter(Q(is_admin=True) | Q(pk__in=project.members.values("user")))


def teams_that_work(projects):
    """{number of the project: [Team]}: the teams to which a task can be given there. Everybody in
    the team who can sign in has to be able to work in the project, because each of them can take
    it. projects: their numbers"""
    workers = defaultdict(set)
    members = Member.objects.filter(project__in=projects, role__in=WORKING_ROLES).order_by()
    for project, user in members.values_list("project", "user"):
        workers[project].add(user)
    teams = []
    for team in Team.objects.prefetch_related("people"):
        active = [person for person in team.people.all() if person.is_active]
        if active:
            teams.append((team, {person.pk for person in active if not person.is_admin}))
    return {
        project: [team for team, people in teams if people <= workers[project]]
        for project in projects
    }


def workers_of(project):
    """The people who can sign in and to whom a task can be given there. The administrator is one
    only as a member."""
    own = project.members.filter(role__in=WORKING_ROLES).values("user")
    return User.objects.working().filter(pk__in=own)


def managers_of(project):
    """managed_projects the other way round"""
    own = project.members.filter(role=Role.MANAGER).values("user")
    return User.objects.working().filter(Q(is_admin=True) | Q(pk__in=own))


def open_project(user, key):
    """The project and the rights in it. A hidden project looks like one that doesn't exist."""
    project = visible_projects(user).select_related("parent").filter(key=key.upper()).first()
    if project is None:
        raise Http404
    return project, rights_in(user, project)
