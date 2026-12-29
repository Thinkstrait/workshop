"""Asking for a decision, answering, and finding out what came of it. Call everything inside a
transaction. Refused is the one of tasks.services."""

from collections import Counter

from django.core.exceptions import PermissionDenied
from django.utils import timezone

from inbox.models import Reason
from inbox.tell import Teller
from people.models import User
from projects.access import people_who_see
from tasks.services import Refused, write_history
from workshop.says import listed, say, word

from .models import Answer, Approval, ApprovalFile, Result, Rule, Vote

LONGEST_REASON = 5000


def possible_approvers(project):
    """(ours, clients): whom somebody can ask about a task of this project"""
    clients = User.objects.filter(access__project=project, is_active=True)
    return people_who_see(project), clients.distinct()


def ask(task, user, values, files):
    """values: question, approver (a list), rule, last_day, without_answer, is_condition, files (what
    was uploaded); files: see workshop.uploads"""
    if values["is_condition"] and task.status.finished:
        raise Refused(
            (
                "is_condition",
                say("The task is {status} already, so nothing can hold it up.", status=task.status),
            )
        )
    approval = Approval.objects.create(
        task=task,
        project=task.project,
        asked_by=user,
        **{
            name: values[name]
            for name in ("question", "rule", "last_day", "without_answer", "is_condition")
        },
    )
    people = values["approver"]
    Vote.objects.bulk_create(Vote(approval=approval, user=person) for person in people)
    for upload in values["files"]:
        one = ApprovalFile(approval=approval, file=upload, name=upload.name, size=upload.size)
        files.append(one.file)
        one.save()
    names = ", ".join(person.name for person in people)
    write_history(
        task,
        user,
        "approval",
        "",
        say("“{approval}”: asked {names}", approval=approval, names=names),
    )
    Teller(user).tell(
        {person.pk: {Reason.WAITING} for person in people},
        project=task.project,
        task=task,
        lines=[say("Please decide: {approval}", approval=approval)],
    )
    return approval


def answer(approval, user, agreed, reason=""):
    """The person can change it until the result is certain."""
    vote = approval.votes.filter(user=user).first()
    if vote is None:
        raise PermissionDenied(say("Only those who were asked can answer this."))
    if approval.project.archived:
        raise PermissionDenied(
            say("This project is in the archive, so nothing can be decided any more.")
        )
    if not approval.is_open:
        raise Refused(
            (None, say("This is decided already: {result}.", result=word(approval.result)))
        )
    if not agreed and not reason:
        raise Refused(("refuse_reason", say("Give a reason, so that it's clear why you refuse.")))
    if len(reason) > LONGEST_REASON:
        raise Refused(
            (
                "refuse_reason",
                say(
                    "The reason: at most {LONGEST_REASON} characters, please.",
                    LONGEST_REASON=LONGEST_REASON,
                ),
            )
        )
    before = word(vote.answer)
    vote.answer = Answer.AGREED if agreed else Answer.REFUSED
    vote.reason, vote.at = reason, timezone.now()
    vote.save()
    about = say("“{approval}”: {answer}", approval=approval, answer=word(vote.answer))
    if reason:
        about = listed([about, reason])
    write_history(approval.task, user, "approval", before, about)
    _find_result(approval, user)


def result_of(rule, answers):
    """What is certain, whatever those say who haven't answered. answers: one for each person, empty
    if there is none yet"""
    count, number = Counter(answers), len(answers)
    agreed, refused = count[Answer.AGREED], count[Answer.REFUSED]
    needed = {Rule.ALL: number, Rule.ONE: 1, Rule.HALF: number // 2 + 1}[rule]
    if agreed >= needed:
        return Result.AGREED
    if number - refused < needed:
        return Result.REFUSED
    return Result.OPEN


def _find_result(approval, actor):
    result = result_of(approval.rule, list(approval.votes.values_list("answer", flat=True)))
    if result == Result.OPEN:
        return
    approval.result, approval.decided_at = result, timezone.now()
    approval.save(update_fields=["result", "decided_at"])
    write_history(
        approval.task,
        None,
        "approval",
        "",
        say("“{approval}” is {result}", approval=approval, result=word(result)),
    )
    task = approval.task
    people = {approval.asked_by_id, *task.watchers.values_list("user", flat=True)}
    Teller(actor).tell(
        {person: {Reason.WATCHED} for person in people},
        project=task.project,
        task=task,
        lines=[say("“{approval}” is {result}.", approval=approval, result=word(result))],
    )


def go_on_without(vote):
    """Whoever was asked isn't here any more, and the others decide. If nobody is left, the task isn't
    held up by it any more."""
    approval = vote.approval
    vote.delete()
    if approval.votes.exists():
        _find_result(approval, None)
    else:
        drop_condition(approval, None)


def drop_condition(approval, user):
    """So that a task isn't held up for ever by a question that was refused, or asked by mistake."""
    if approval.is_condition:
        approval.is_condition = False
        approval.save(update_fields=["is_condition"])
        write_history(
            approval.task,
            user,
            "approval",
            "",
            say("“{approval}” isn't a condition any more", approval=approval),
        )


def decide_by_time(day):
    """Part of the daily work: the last day of these is over. Whoever hasn't answered counts as it was
    chosen when it was asked. Returns how many approvals were decided."""
    found = Approval.objects.filter(result=Result.OPEN, last_day__lt=day, project__archived_at=None)
    found = list(found.select_related("task__project", "project"))
    for approval in found:
        missing = approval.votes.filter(answer="")
        missing.update(answer=approval.without_answer, at=timezone.now(), by_time=True)
        _find_result(approval, None)
    return len(found)


def rows_for(task, user):
    """For the page of a task: each with .rows (its votes), .mine (the vote of this person) and
    .can_answer"""
    found = list(
        task.approvals.select_related("asked_by", "project").prefetch_related(
            "files", "votes__user"
        )
    )
    for one in found:
        prepare(one, user)
    return found


def prepare(approval, user):
    votes = list(approval.votes.all())
    approval.given = [vote for vote in votes if vote.answer]
    approval.left = [vote for vote in votes if not vote.answer]
    approval.mine = next((vote for vote in votes if vote.user_id == user.pk), None)
    approval.can_answer = bool(approval.is_open and approval.mine and not approval.project.archived)
    return approval
