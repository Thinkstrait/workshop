"""Projects inside projects."""

from collections import defaultdict

from .models import Project


def _children(projects):
    children = defaultdict(list)
    for project in projects:
        children[project.parent_id].append(project)
    return children


def as_tree(projects):
    """Yields (depth, project), each project directly under the one it belongs to.
    If that one isn't in the list (perhaps hidden from the reader), it stands at the top."""
    projects = list(projects)
    present = {p.pk for p in projects}
    children = _children(projects)

    def walk(siblings, depth):
        for project in siblings:
            yield depth, project
            yield from walk(children[project.pk], depth + 1)

    yield from walk([p for p in projects if p.parent_id not in present], 0)


def around(project):
    """The numbers of the projects that this one is in, the nearest first."""
    parents = dict(Project.objects.values_list("pk", "parent_id"))
    found, above = [], project.parent_id
    while above:
        found.append(above)
        above = parents[above]
    return found


def inside(project, projects):
    """Those of the given projects that are inside this one, at any depth."""
    children = _children(projects)
    found, waiting = [], [project.pk]
    while waiting:
        for child in children[waiting.pop()]:
            found.append(child)
            waiting.append(child.pk)
    return found
