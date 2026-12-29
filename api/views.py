"""The addresses for other programs. Who may come in is decided in api.middleware."""

import logging
from functools import wraps

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied, RequestDataTooBig
from django.core.files.uploadedfile import TemporaryUploadedFile
from django.db import OperationalError, transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.http.request import UnreadablePostError
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import csrf_exempt

from custom.models import find
from hours.forms import EntryForm
from hours.models import WorkKind
from hours.services import enter
from people.models import User
from projects.access import (
    listed_projects,
    managed_projects,
    manages_any,
    open_project,
    visible_projects,
)
from tasks import services
from tasks.changing import open_task
from tasks.columns import COMPARISONS, ME
from tasks.fields import key_of
from tasks.forms import NOBODY
from tasks.lists import FILTERS, PAGE, PARAMETERS, Scope, TaskList, all_labels
from tasks.models import Attachment, Milestone, Task
from tasks.services import ChangedMeanwhile, Refused
from workshop.says import is_german
from workshop.uploads import files_go_too

from . import shown
from .middleware import error
from .sent import body_of, loose_text_of, only, text_of, yes_or_no
from .tasks import NoProject, as_json, change, make, person_with, read

log = logging.getLogger("django.api")


def address(**methods):
    """One address: what is done for each method. The functions return what is to be sent, or that
    with a status, or a whole answer."""

    @csrf_exempt
    def view(request, *args, **kwargs):
        do = methods.get("GET" if request.method == "HEAD" else request.method)
        if not do:
            answer = error(f"This address only takes {' and '.join(methods)}.", 405)
            answer["Allow"] = ", ".join(methods)
            return answer
        if do is not methods.get("GET") and not request.api_key.may_write:
            return error("This key is only for reading.", 403)
        try:
            found = do(request, *args, **kwargs)
        except Refused as refusal:
            sentences = " ".join(dict.fromkeys(str(reason) for _, reason in refusal.reasons))
            return error(sentences, 400, refusal.reasons[0][0])
        except ChangedMeanwhile:
            number = kwargs["number"]
            task = Task.objects.filter(pk=number).first()
            return error(
                f"Task {number} has been changed since you read it, its version is "
                f"{task.version if task else 'gone'} now. Read it again.", 409, "version",
            )  # fmt: skip
        except NoProject as key:
            return error(f"There is no project “{key}”, or you can't see it.", 404, "project")
        except PermissionDenied as why:
            return error(str(why) or "You can't do that.", 403)
        except Http404 as why:
            known = str(why) if why.args and not str(why).startswith("No ") else ""
            return error(known or "This doesn't exist, or you can't see it.", 404)
        except RequestDataTooBig:
            return error("The body is too large.", 400)
        except UnreadablePostError:
            return error("The body didn't arrive completely.", 400)
        except OperationalError:
            log.exception("The database didn't answer")
            answer = error("Too much is being written at the moment. Try it again.", 503)
            answer["Retry-After"] = "5"
            return answer
        if isinstance(found, HttpResponse) or hasattr(found, "streaming_content"):
            return found
        content, status = found if isinstance(found, tuple) else (found, 200)
        return JsonResponse(content, status=status)

    return view


def _in_one_go(do):
    """All of it or nothing"""

    @wraps(do)
    def inner(*args, **kwargs):
        with transaction.atomic():
            return do(*args, **kwargs)

    return inner


# Lists


def _parameters(request, *names):
    """What stands behind the question mark, the page as a number"""
    given = {name: value for name, value in request.GET.items()}
    only(given, (*names, "page"), "this address")
    text = given.get("page", "").strip() or "1"
    if not (text.isascii() and text.isdigit() and 0 < len(text) < 10 and int(text)):
        raise Refused(("page", "page: this must be a whole number from 1 on."))
    return given, int(text)


def _part(found, page):
    return found[(page - 1) * PAGE : page * PAGE]


def _listed(name, found, page, show):
    """found: a query"""
    return {"total": found.count(), "page": page, name: [show(one) for one in _part(found, page)]}


def _project_in(user, given):
    """(project, rights) of the parameter; both None without one"""
    if not given.get("project"):
        return None, None
    try:
        return open_project(user, given["project"].strip())
    except Http404:
        raise NoProject(given["project"]) from None


def _list(request):
    names = [name for name in PARAMETERS if name not in ("columns", "group")]
    given, page = _parameters(request, "project", *names)
    user = request.user
    project, rights = _project_in(user, given)
    scope = Scope(user, project, rights)
    given["status"] = given.get("status") or "all"
    if given.get("assignee"):
        given["assignee"], nothing = _whose(given["assignee"].strip(), scope, user)
    else:
        nothing = False
    entries, _ = scope.understand(given)
    _all_understood(given, entries, scope)
    found = TaskList(scope, entries, all_labels())
    if found.reasons:
        raise Refused(*((_filter_of(reason), reason) for reason in found.reasons))
    rows = [] if nothing else found.rows
    numbers = [row.pk for row in _part(rows, page)]
    tasks = Task.objects.select_related("project", "type", "status", "assignee").in_bulk(numbers)
    tasks = [tasks[number] for number in numbers if number in tasks]
    managed = scope.managed
    if project and project.archived and rights.reads_all:
        managed = {project.pk}
    return {
        "total": len(rows),
        "page": page,
        "tasks": shown.tasks(tasks, lambda project: project.pk in managed),
    }


def _whose(email, scope, user):
    """The key of the person in the list, and whether they can't have a task there at all"""
    if email == NOBODY:
        return NOBODY, False
    if email == ME:
        return key_of(user), not scope.people.filter(pk=user.pk).exists()
    for person in scope.people:
        if email.casefold() == person.shown_email.casefold():
            return key_of(person), False
    if person := person_with(email):
        if manages_any(user) or _colleagues(user).filter(pk=person.pk).exists():
            return key_of(person), True
    raise Refused(("assignee", "assignee: there is nobody with this e-mail address."))


def _all_understood(given, entries, scope):
    """On the page, what makes no sense is left out and the list is shown all the same. A program
    wouldn't notice."""
    if given["status"] not in ("all", "open") and not find(scope.statuses, given["status"]):
        possible = ", ".join(["open", "all", *map(str, scope.statuses)])
        raise Refused(("status", f"status: possible are {possible}."))
    if given.get("type") and not entries["type"]:
        raise Refused(("type", f"type: possible are {', '.join(map(str, scope.types))}."))
    for name in ("filter_field", "sort_1", "sort_2", *(f"field_{i}" for i in FILTERS)):
        if given.get(name) and not entries.get(name):
            raise Refused((name, f"{name}: there is no field “{given[name][:100]}”."))
    for i in FILTERS:
        name = f"is_{i}"
        if given.get(name) and given[name] not in COMPARISONS:
            raise Refused((name, f"{name}: possible are {', '.join(COMPARISONS)}."))


def _filter_of(reason):
    """The reasons begin like "Filter 2, due: ...", see TaskList"""
    return f"value_{reason.removeprefix('Filter ')[:1]}"


def _projects(request):
    _, page = _parameters(request)
    found = listed_projects(request.user).select_related("parent").order_by("key")
    seen = set(visible_projects(request.user).values_list("pk", flat=True))

    def show(project):
        if project.parent_id not in seen:
            project.parent = None  # hidden from the person
        return shown.project(project)

    return _listed("projects", found, page, show)


def _colleagues(user):
    """Whom the person meets in their projects anyway, and themselves"""
    seen = visible_projects(user)
    return User.objects.working().filter(member_of__project__in=seen).distinct() | (
        User.objects.filter(pk=user.pk).distinct()
    )


def _people(request):
    given, page = _parameters(request, "project")
    user = request.user
    project, _ = _project_in(user, given)
    if project:
        found = User.objects.working().filter(member_of__project=project).distinct()
    elif user.limited_to is None and manages_any(user):
        found = User.objects.working()
    else:
        found = _colleagues(user)
    return _listed("people", found.order_by("name", "email"), page, shown.person)


def _milestones(request):
    given, page = _parameters(request, "project")
    project, _ = _project_in(request.user, given)
    projects = [project] if project else listed_projects(request.user)
    found = Milestone.objects.filter(project__in=projects).select_related("project")
    managed = set(managed_projects(request.user).values_list("pk", flat=True))
    return _listed(
        "milestones", found, page, lambda one: shown.milestone(one, one.project_id in managed)
    )


# One task


@_in_one_go
def _make(request):
    task, is_new = make(request.user, body_of(request))
    return as_json(request.user, task), 201 if is_new else 200


def _read(request, number):
    open_task(request.user, number)
    return as_json(request.user, read(number))


@_in_one_go
def _change(request, number):
    return as_json(request.user, change(request.user, number, body_of(request)))


@_in_one_go
def _delete(request, number):
    task, rights = open_task(request.user, number)
    rights.require_manage()
    if "version" in request.GET and request.GET["version"] != str(task.version):
        raise ChangedMeanwhile
    services.delete_task(task, request.user)
    return {"deleted": number}


def _comments(request, number):
    _, page = _parameters(request)
    task, _ = open_task(request.user, number)
    return _listed("comments", task.comments.select_related("author"), page, shown.comment)


@_in_one_go
def _comment(request, number):
    task, rights = open_task(request.user, number)
    rights.require_work()
    given = body_of(request)
    only(given, ("text", "for_client"), "a comment")
    text = text_of(given, "text").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        raise Refused(("text", "Write something first."))
    if "\0" in text:
        raise Refused(("text", "text: a character in it isn't allowed."))
    comment, _ = services.add_comment(task, request.user, text, yes_or_no(given, "for_client"))
    return shown.comment(comment), 201


HOURS = {"work_kind": "kind", "for_person": "person"}


@_in_one_go
def _hours(request, number):
    task, rights = open_task(request.user, number)
    rights.require_work()
    given, user = body_of(request), request.user
    only(given, ("day", "time", "kind", "note", "person"), "an entry of hours")
    entries = {
        "day": text_of(given, "day"),
        "time": loose_text_of(given, "time"),
        "note": text_of(given, "note"),
        "work_kind": EntryForm(task=task, user=user, rights=rights).initial["work_kind"],
        "for_person": user.pk,
    }
    if kind := text_of(given, "kind").strip():
        kinds = {str(one).casefold(): one for one in WorkKind.objects.filter(active=True)}
        if kind.casefold() not in kinds:
            raise Refused(("kind", f"kind: possible are {', '.join(map(str, kinds.values()))}."))
        entries["work_kind"] = kinds[kind.casefold()].pk
    if email := text_of(given, "person").strip():
        person = user if email == ME else person_with(email)
        if person != user and not rights.manage:
            raise PermissionDenied("Only a manager of this project can enter hours for others.")
        entries["for_person"] = person.pk if person else 0
    form = EntryForm(entries, task=task, user=user, rights=rights)
    if not form.is_valid():
        raise Refused(
            *(
                (HOURS.get(name, name), why)
                for name, errors in form.errors.items()
                for why in errors
            )
        )
    values = form.values()
    try:
        entry = enter(user, task, values.pop("user"), **values)
    except Refused as refusal:
        raise Refused(*((HOURS.get(name, name), why) for name, why in refusal.reasons)) from None
    return shown.entry(entry), 201


# Files

PIECE = 64 * 1024


def _files(request, number):
    _, page = _parameters(request)
    task, _ = open_task(request.user, number)
    return _listed("files", task.attachments.all(), page, shown.file)


def _pieces(request):
    """The body as it comes in. Without a length it is sent in chunks: the server puts them
    together, but Django would take it for empty."""
    source = request
    if "chunked" in request.headers.get("Transfer-Encoding", "").lower():
        source = request.environ["wsgi.input"]
    while piece := source.read(PIECE):
        yield piece


def _add_file(request, number):
    task, rights = open_task(request.user, number)
    rights.require_work()
    only(request.GET, ("name",), "this address")
    name = request.GET.get("name", "").replace("\\", "/").rpartition("/")[2].strip()
    if not name:
        raise Refused(("name", "name: say what the file is called, like ?name=plan.pdf."))
    if len(name) > 255:
        raise Refused(("name", "The name of the file is too long."))
    if not name.isprintable():
        raise Refused(("name", "name: a character in it isn't allowed."))
    with TemporaryUploadedFile("sent", "application/octet-stream", 0, None) as upload:
        size = 0
        for piece in _pieces(request):
            upload.write(piece)
            size += len(piece)
        length = request.headers.get("Content-Length", "")
        if length.isdigit() and int(length) != size:
            raise UnreadablePostError
        upload.size = size
        upload.seek(0)
        with files_go_too() as files, transaction.atomic():
            open_task(request.user, number)  # it could be deleted by now
            attachment = Attachment(
                task=task, name=name, size=size, added_by=request.user, file=upload
            )
            files.append(attachment.file)
            attachment.save()
    return {"id": attachment.pk}, 201


def _file(request, pk):
    file = get_object_or_404(Attachment.objects.select_related("task"), pk=pk)
    open_task(request.user, file.task_id)
    try:
        content = file.file.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    return FileResponse(
        content, as_attachment=True, filename=file.name, content_type="application/octet-stream"
    )


tasks = address(GET=_list, POST=_make)
task = address(GET=_read, PATCH=_change, DELETE=_delete)
comments = address(GET=_comments, POST=_comment)
hours = address(POST=_hours)
files = address(GET=_files, POST=_add_file)
file = address(GET=_file)
projects = address(GET=_projects)
people = address(GET=_people)
milestones = address(GET=_milestones)


@csrf_exempt
def nothing(request, rest):
    return error("There is no such address, see /api-help.", 404)


@login_not_required
def help_page(request):
    base = request.build_absolute_uri("/").rstrip("/")
    page = "api/help_de.html" if is_german() else "api/help.html"
    return render(request, page, {"base": base})
