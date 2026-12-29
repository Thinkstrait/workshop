from functools import reduce
from operator import and_

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Case, Q, When
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from clients.card import OnTask
from clients.shown import as_typed
from custom.models import all_fields, find, shown_values
from documents.access import documents_of
from hours.on_task import HoursOf
from inbox.access import mark_read
from inbox.models import Message
from projects.access import open_project, working_projects
from projects.models import WORKING_ROLES
from skills.forms import NeededSkillForm
from skills.models import Skill
from things.forms import ReservationForm
from things.models import Thing
from wiki.access import Wiki
from wiki.finding import found_pages
from wiki.shown import Showing
from workload.plan import missing_in
from workshop.says import listed, say
from workshop.search import split_words, words_in

from . import services
from .changing import changed_by_others, open_task
from .fields import (
    CALCULATED,
    DAYS_LABEL,
    LABELS,
    as_text,
    days_of,
    entries_of,
    here,
    labels_of,
    number_in,
    texts_here,
    texts_of,
)
from .forms import (
    CheckPointForm,
    CommentForm,
    EditCommentForm,
    EditTaskForm,
    FileForm,
    MoveForm,
    RelationForm,
    RepeatForm,
    SearchForm,
    TaskForm,
)
from .models import Attachment, Comment, Relation, Task
from .moving import targets
from .repeats import describe, next_day
from .services import (
    Refused,
    add_relation,
    can_remove,
    copy_task,
    create_task,
    delete_task,
    remove_relation,
    update_task,
    watch,
)
from .stretches import too_much
from .telling import tell_moved, tell_notes

SEARCH_LIMIT = 200


def new_task(request, key):
    project, rights = open_project(request.user, key)
    rights.require_work()
    form = TaskForm(
        request.POST or None,
        project=project,
        manage=rights.manage,
        initial={"parent": request.GET.get("parent", "")},
    )
    if request.method == "POST":
        try:
            with transaction.atomic():
                if form.is_valid():
                    task, moved = create_task(
                        request.user, project, form.cleaned_data, form.own_values
                    )
        except Refused as refusal:
            _explain(form, refusal)
        if form.is_valid():
            if warning := too_much(task.stretch):
                messages.info(request, warning)
            tell_notes(request, task.notes)
            tell_moved(request, moved)
            _tell_not_told(request, task.not_told)
            return redirect("task", task.pk)
    return render(
        request,
        "tasks/new_task.html",
        {"project": project, "rights": rights, "form": form, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )


def _explain(form, refusal):
    for field, reason in refusal.reasons:
        form.add_error(field, reason)


def _tell_not_told(request, names):
    """People who were mentioned and don't hear of it"""
    if names:
        messages.warning(
            request,
            say("Not told, because they can't see this task: {names}.", names=listed(names)),
            extra_tags="mention-problem",  # also the data-testid of the message
        )


def task(request, number):
    if request.method != "POST":
        return task_page(request, *open_task(request.user, number))
    try:
        return _save_task(request, number)
    except Refused as refusal:  # and everything is undone
        task, rights = open_task(request.user, number)
        form = EditTaskForm(request.POST, task=task, rights=rights)
        _explain(form, refusal)
        return task_page(request, task, rights, form=form, reasons=form.reasons())


def _save_task(request, number):
    with transaction.atomic():
        task, rights = open_task(request.user, number)
        rights.require_work()
        form = EditTaskForm(request.POST, task=task, rights=rights)
        valid = form.is_valid()
        values = form.cleaned_data
        seen_version = values.pop("version", None)
        # Checked before anything else: what was typed belongs to an older state of the task.
        changes = changes_since(task, seen_version or 0, rights)
        if changes is not None:
            return _changed_meanwhile(request, task, rights, form, changes)
        if not valid:
            return task_page(request, task, rights, form=form, reasons=form.reasons())
        comment, reason = values.pop("step_comment"), values.pop("skill_reason", "")
        outcome = update_task(
            task, request.user, task.version, values, form.own_values, comment, reason
        )
        if outcome.changes or comment:
            messages.success(request, say("Saved."))
        else:
            messages.info(request, say("Nothing was changed."))
        tell_notes(request, outcome.notes)
        tell_moved(request, outcome.moved)
        _tell_not_told(request, outcome.not_told)
    return redirect("task", task.pk)


def _history(task, rights):
    """The newest first, without the fields that the person must not see."""
    changes = task.changes.select_related("user", "own_field")
    return [change for change in changes if rights.reads_all or not change.hidden]


def changes_since(task, seen_version, rights):
    """None if the task is still as the person has seen it. When only fields were changed that
    this person can't see, it is: they can't undo it, and must not learn of it."""
    if seen_version == task.version:
        return None
    changes = task.changes.filter(version__gt=seen_version).select_related("user", "own_field")
    if not rights.manage and 0 < seen_version < task.version:
        unseen = {change.version for change in changes if change.hidden}
        unseen -= {change.version for change in changes if not change.hidden}
        if len(unseen) == task.version - seen_version:
            return None
    return [change for change in changes if rights.reads_all or not change.hidden]


def _changed_meanwhile(request, task, rights, form, changes):
    """Nothing is saved. The form then shows the present state of every field that somebody
    else has changed, and what this person typed in all others. So saving it again can't undo
    the work of the other one, and what didn't find a place is listed to be copied."""
    before = {change.key: change.old for change in changes}  # newest first: the oldest wins
    own_labels = {own.key: own.shown for own in form.own if not own.calculated}
    labels = LABELS | {"days": DAYS_LABEL} | own_labels
    now = texts_of(task) | {key: form.fields[key].initial for key in own_labels}
    now["days"] = form.now["days"]
    if before.keys() & {"start", "due"} or form.data.get("days") == form.seen_days():
        before["days"] = form.seen_days()
    entries = entries_of(task) | {"version": task.version}
    entries |= {name: form.data.get(name, "") for name in ("step_comment", "skill_reason")}
    not_taken = []
    # What can't be typed by now is shown as it is, whatever was typed before.
    before |= {field: before.get(field, now[field]) for field in form.locked}
    statuses = form.fields["status"].things
    for field, label in labels.items():
        if field not in form.data:
            continue
        typed = form.data[field].replace("\r\n", "\n").strip()
        if field == "status" and not find(statuses, typed):  # not possible any more
            before.setdefault(field, now[field])
        if field not in before:
            entries[field] = typed
            continue
        if field in ("assignee", "milestone"):  # sent as a key
            typed = form.fields[field].labels.get(typed, "")
        if typed not in (before[field], now[field]):
            not_taken.append((label, _typed_here(form, field, typed)))
    form = EditTaskForm(task=task, rights=rights, entries=entries)
    # What was typed for another type than the one that the task has by now
    for own in form.own:
        if not own.calculated and not own.in_type(form.type.pk):
            typed = entries.get(own.key, now[own.key])
            if typed != now[own.key]:
                not_taken.append((own.shown, own.here(typed)))
    return task_page(
        request,
        task,
        rights,
        form=form,
        reasons=[
            say(
                "Not saved: this task has been changed since you opened it. The form now shows those changes together with your other entries. Please check it and save again."
            )
        ],
        status=409,
        meanwhile=changes,
        not_taken=not_taken,
    )


def _typed_here(form, field, typed):
    own = {own.key: own for own in form.own}
    return own[field].here(typed) if field in own else here(field, typed)


def task_page(request, task, rights, form=None, reasons=(), status=None, time_form=None, **more):
    """time_form: the one for hours, if something in it was refused; like it skill_form and
    thing_form"""
    mark_read(Message.objects.filter(user=request.user, task=task))
    if form is None and rights.work:
        form = EditTaskForm(task=task, rights=rights)
    way_up = []
    while (above := way_up[0] if way_up else task).parent_id:
        way_up.insert(0, above.parent)
    relations, hidden_relations = _relations_of(task, request.user)
    repeat = task.repeat if not task.project.is_template else None
    if "move_form" not in more:
        projects = targets(request.user, task) if rights.manage else None
        more["move_form"] = MoveForm(projects=projects) if projects else None
    checklist = list(task.checklist.all())
    watchers = list(task.watchers.select_related("user"))
    comments = list(task.comments.select_related("author"))
    showing = Showing(Wiki(request.user, task.project, rights))
    showing.look_up_tasks(task.description, *(comment.text for comment in comments))
    for comment in comments:
        from_us = comment.author.is_ours
        comment.html = showing.text(comment.text) if from_us else as_typed(comment.text)
    report = getattr(task, "client_report", None)
    untouched = report and task.description == report.text
    return render(
        request,
        "tasks/task.html",
        {
            "task": task,
            "project": task.project,
            "rights": rights,
            "form": form,
            "texts": texts_here(task),
            "description": as_typed(report.text) if untouched else showing.text(task.description),
            "clients": OnTask(task, request.user, rights, more.pop("ask_form", None)),
            "days": as_text(days_of(task)),
            "own_texts": _own_texts(task, rights) if not rights.work else [],
            "way_up": way_up,
            "subtasks": task.subtasks.select_related("assignee", "team", "status"),
            "durations": task.durations(),
            "calculated_names": [LABELS[field] for field in CALCULATED],
            "relations": relations,
            "hidden_relations": hidden_relations,
            "relation_form": RelationForm(),
            "checklist": checklist,
            "check_done": sum(point.checked for point in checklist),
            "check_form": CheckPointForm(),
            "watchers": watchers,
            "watching": any(watcher.user_id == request.user.pk for watcher in watchers),
            "comment_form": CommentForm(),
            "file_form": FileForm(),
            "comments": comments,
            "files": task.attachments.select_related("added_by"),
            "documents": documents_of(task, request.user),
            "from_entry": getattr(task, "from_entry", None),
            "changes": _history(task, rights),
            "hours": HoursOf(task, request.user, rights, time_form),
            "missing": missing_in(task),
            "repeat": repeat,
            "repeat_text": describe(repeat) if repeat else "",
            "next_day": next_day(task) if repeat else None,
            "row": repeat.tasks.order_by("-pk")[:12] if repeat else [],
            "repeat_form": RepeatForm(task=task),
            "needed_skills": list(task.needed_skills.select_related("skill")),
            "any_skills": Skill.objects.exists(),
            "skill_form": NeededSkillForm(),
            "reservations": list(task.reservations.select_related("thing")),
            "any_things": Thing.objects.filter(how_many__gt=0).exists(),
            "thing_form": ReservationForm(initial={"from": task.start, "to": task.due}),
            "reasons": reasons,
            **more,
        },
        status=status or (422 if reasons else 200),
    )


def _own_texts(task, rights):
    """The administrator's fields for somebody who can only look"""
    raws = dict(task.values.values_list("field", "raw"))
    shown = shown_values(all_fields(), task.type_id, task.project_id, raws, manage=rights.reads_all)
    return [(own, own.here(text)) for own, text in shown]


def _relations_of(task, user):
    """The dependencies as seen from this task, and how many lead to tasks that are hidden from
    the person. Only those who can change both tasks can take a dependency out."""
    relations = Relation.objects.filter(Q(first=task) | Q(second=task))
    others = {r.pk: r.second_id if r.first_id == task.pk else r.first_id for r in relations}
    visible = (
        Task.objects.visible_to(user)
        .select_related("project", "status")
        .in_bulk(set(others.values()))
    )
    sides = {value: name for name, value in RelationForm.SIDES.items()}
    projects = {other.project for other in visible.values()}
    removable = {project.pk: can_remove(user, task.project, project) for project in projects}
    rows = [
        {
            "pk": relation.pk,
            "side": sides[relation.kind, relation.first_id == task.pk],
            "other": visible[others[relation.pk]],
            "gap": relation.gap,
            "removable": not task.project.archived
            and removable[visible[others[relation.pk]].project_id],
        }
        for relation in relations
        if others[relation.pk] in visible
    ]
    return rows, len(relations) - len(rows)


def new_relation(request, number):
    if request.method != "POST":
        return redirect("task", number)
    form = RelationForm(request.POST)
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_work()
            if form.is_valid():
                other = Task.objects.visible_to(request.user).select_related("project")
                other = other.filter(pk=form.cleaned_data["other"]).first()
                if other is None:
                    raise Refused(
                        (
                            "other",
                            say("There is no task {other}.", other=form.cleaned_data["other"]),
                        )
                    )
                kind, is_first = form.SIDES[form.cleaned_data["relation"]]
                first, second = (task, other) if is_first else (other, task)
                gap = form.cleaned_data["gap"] or 0
                moved = add_relation(request.user, kind, first, second, gap)
    except Refused as refusal:
        _explain(form, refusal)
    if not form.is_valid():
        task, rights = open_task(request.user, number)
        return task_page(request, task, rights, relation_form=form, reasons=form.reasons())
    tell_moved(request, moved)
    return redirect(_part(number, "dependencies", moved))


def _part(number, part, top=False):
    """Back to where the person was on the page, or to the top when there is a message."""
    return f"/t/{number}" if top else f"/t/{number}#{part}"


@require_POST
@transaction.atomic
def delete_relation(request, number, pk):
    task, _ = open_task(request.user, number)
    relations = Relation.objects.filter(Q(first=task) | Q(second=task))
    remove_relation(request.user, get_object_or_404(relations, pk=pk))
    return redirect(_part(number, "dependencies"))


def add_check(request, number):
    if request.method != "POST":
        return redirect("task", number)
    form = CheckPointForm(request.POST)
    with transaction.atomic():
        task, rights = open_task(request.user, number)
        rights.require_work()
        if form.is_valid():
            task.checklist.create(text=form.cleaned_data["check_text"])
    if not form.is_valid():
        return task_page(request, task, rights, check_form=form, reasons=form.reasons())
    return redirect(_part(number, "checklist"))


@require_POST
@transaction.atomic
def set_checked(request, number, pk):
    """Called by the checkbox itself."""
    task, rights = open_task(request.user, number)
    rights.require_work()
    if not task.checklist.filter(pk=pk).update(checked=request.POST.get("checked") == "1"):
        raise Http404
    return HttpResponse(status=204)


@require_POST
@transaction.atomic
def delete_check(request, number, pk):
    task, rights = open_task(request.user, number)
    rights.require_work()
    task.checklist.filter(pk=pk).delete()
    return redirect(_part(number, "checklist"))


@require_POST
@transaction.atomic
def set_watching(request, number, watching):
    """Whoever sees the task can watch it."""
    task, rights = open_task(request.user, number)
    rights.require_open()
    if watching:
        watch(task, request.user)
    else:
        task.watchers.filter(user=request.user).delete()
    return redirect(_part(number, "watchers"))


@require_POST
def copy(request, number):
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_work()
            made = copy_task(task, request.user)
    except Refused as refusal:
        reasons = [reason for _, reason in refusal.reasons]
        return task_page(request, *open_task(request.user, number), reasons=reasons)
    messages.success(request, say("This is the copy of task {number}.", number=task.pk))
    if made.parent_id != task.parent_id:
        messages.info(
            request, say("It has no parent task, because the one of the original is done.")
        )
    return redirect("task", made.pk)


@require_POST
def delete(request, number):
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            rights.require_manage()
            parent, title = task.parent_id, task.title
            moved = delete_task(task, request.user)
    except Refused as refusal:
        reasons = [reason for _, reason in refusal.reasons]
        return task_page(request, *open_task(request.user, number), reasons=reasons)
    messages.success(
        request,
        say(
            "Task {number} “{title}” is deleted. A manager can bring it back for 30 days.",
            number=number,
            title=title,
        ),
    )
    tell_moved(request, moved)
    return redirect("task", parent) if parent else redirect("project-tasks", task.project.key)


def add_comment(request, number):
    task, rights = open_task(request.user, number)
    if request.method != "POST":
        return redirect("task", number)
    rights.require_work()
    form = CommentForm(request.POST)
    if not form.is_valid():
        return task_page(request, task, rights, comment_form=form, reasons=form.reasons())
    with transaction.atomic():
        task, _ = open_task(request.user, number)  # it could be deleted by now
        comment, not_told = services.add_comment(
            task,
            request.user,
            form.cleaned_data["comment"],
            form.cleaned_data["comment_for_client"],
        )
    _tell_not_told(request, not_told)
    return redirect(_part(number, f"comment-{comment.pk}", not_told))


def edit_comment(request, number, pk):
    task, rights = open_task(request.user, number)
    rights.require_open()
    comment = get_object_or_404(task.comments, pk=pk)
    if comment.author_id != request.user.pk:
        raise PermissionDenied(say("Only the person who wrote a comment can correct it."))
    form = EditCommentForm(request.POST or None, initial={"comment_text": comment.text})
    if request.method == "POST" and form.is_valid():
        not_told = []
        if form.cleaned_data["comment_text"] != comment.text:
            with transaction.atomic():
                comment, not_told = services.correct_comment(
                    comment, request.user, form.cleaned_data["comment_text"]
                )
        _tell_not_told(request, not_told)
        return redirect(_part(number, f"comment-{comment.pk}", not_told))
    return render(
        request,
        "tasks/edit_comment.html",
        {
            "task": task,
            "project": task.project,
            "form": form,
            "for_client": comment.for_client,
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


def add_file(request, number):
    task, rights = open_task(request.user, number)
    if request.method != "POST":
        return redirect("task", number)
    rights.require_work()
    form = FileForm(request.POST, request.FILES)
    if not form.is_valid():
        return task_page(request, task, rights, reasons=form.reasons())
    upload = form.cleaned_data["file"]
    attachment = Attachment(
        task=task, name=upload.name, size=upload.size, added_by=request.user, file=upload
    )
    try:
        with transaction.atomic():
            open_task(request.user, number)  # it could be deleted by now
            attachment.save()
    except Exception:
        attachment.file.delete(save=False)
        raise
    return redirect(f"/t/{number}#files")


@require_safe
def download(request, number, pk):
    task, _ = open_task(request.user, number)
    attachment = get_object_or_404(task.attachments, pk=pk)
    try:
        content = attachment.file.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    # Always saved, never shown: a file could contain a page with scripts.
    return FileResponse(
        content,
        as_attachment=True,
        filename=attachment.name,
        content_type="application/octet-stream",
    )


@require_safe
def my_tasks(request):
    return _my_tasks_page(request)


def _my_tasks_page(request, reasons=()):
    tasks = Task.objects.visible_to(request.user).listed().open().by_urgency().for_list()
    return render(
        request,
        "tasks/my_tasks.html",
        {
            "tasks": tasks.filter(assignee=request.user),
            "team_tasks": _team_tasks(request.user, tasks),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


def _team_tasks(user, tasks):
    """What the teams of the person have to do, with .can_take, and .people for the lead: those
    to whom it can be handed out"""
    found = list(tasks.filter(team__in=user.teams.all()))
    projects = {task.project_id for task in found}
    can_work = set(working_projects(user).filter(pk__in=projects).values_list("pk", flat=True))
    people = {}
    for task in found:
        task.can_take, task.people = task.project_id in can_work, None
        if task.team.lead_id == user.pk:
            pair = task.team_id, task.project_id
            if pair not in people:
                people[pair] = labels_of(_people_for(task), []).items()
            task.people = people[pair]
    return found


def _people_for(task):
    """Those in its team who can do it"""
    workers = task.project.members.filter(role__in=WORKING_ROLES).values("user")
    can_work = Q(pk__in=workers) | Q(is_admin=True)
    return task.team.people.filter(can_work, is_active=True)


def _for_the_team(request, number, choose):
    """Gives a task of a team to one person in it. choose: a function that gets the task and says
    to whom"""
    if request.method != "POST":
        return redirect("my-tasks")
    try:
        with transaction.atomic():
            task, rights = open_task(request.user, number)
            seen = number_in(request.POST.get("version", ""))
            if reasons := changed_by_others(task, request.user, seen, ["assignee"], "page"):
                raise Refused(*reasons)
            if not task.team:
                raise Refused(
                    (None, say("Task {number} isn't a task of a team any more.", number=number))
                )
            if not task.team.people.filter(pk=request.user.pk).exists():
                raise PermissionDenied(
                    say("Only somebody in the team “{name}” can do that.", name=task.team.name)
                )
            rights.require_work()
            person = choose(task)
            values = {"assignee": person}
            outcome = update_task(task, request.user, task.version, values)
    except Refused as refusal:
        return _my_tasks_page(request, list(dict.fromkeys(r for _, r in refusal.reasons)))
    whose = "yours" if person == request.user else say("given to {name}", name=person.name)
    messages.success(
        request,
        say(
            "Task {number} “{title}” is {whose} now.", number=number, title=task.title, whose=whose
        ),
    )
    tell_notes(request, outcome.notes)
    return redirect("my-tasks")


def take(request, number):
    return _for_the_team(request, number, lambda task: request.user)


def hand_out(request, number):
    def choose(task):
        if task.team.lead_id != request.user.pk:
            raise PermissionDenied(say("Only the lead of the team can hand out its tasks."))
        chosen = number_in(request.POST.get("hand_to", ""))
        person = _people_for(task).filter(pk=chosen).first()
        if person is None:
            raise Refused((None, say("Choose somebody from the list to whom the task is handed.")))
        return person

    return _for_the_team(request, number, choose)


@require_safe
def search(request):
    form = SearchForm(request.GET or None)
    text = form.cleaned_data["search"] if form.is_valid() else ""
    tasks, pages = [], []
    if text:
        pages = found_pages(request.user, text, SEARCH_LIMIT + 1)
        tasks = Task.objects.visible_to(request.user).filter(
            _matches(text), project__is_template=False
        )
        number_first = Case(When(pk=number_in(text) or 0, then=0), default=1)
        tasks = list(tasks.order_by(number_first, "-pk").for_list()[: SEARCH_LIMIT + 1])
    return render(
        request,
        "tasks/search.html",
        {
            "form": form,
            "text": text,
            "tasks": tasks[:SEARCH_LIMIT],
            "pages": pages[:SEARCH_LIMIT],
            "more_pages": len(pages) > SEARCH_LIMIT,
            "limit": SEARCH_LIMIT if len(tasks) > SEARCH_LIMIT else None,
        },
    )


def _matches(text):
    """Every word is in the title, the description or a comment; or it's the number."""
    by_word = reduce(
        and_,
        (
            words_in(word, "title", "description")
            | Q(pk__in=Comment.objects.filter(words_in(word, "text")).values("task"))
            for word in split_words(text)
        ),
    )
    number = number_in(text)
    return by_word if number is None else by_word | Q(pk=number)
