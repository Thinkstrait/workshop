"""What a task asks for. It is written into the history of the task, because it decides who can do it.
Call inside a transaction; a Refused must undo it."""

from tasks.services import Refused, write_history
from workshop.says import say

from .models import NeededSkill


def add_needed(user, task, skill, level):
    """The same skill again only sets another level."""
    before = NeededSkill.objects.filter(task=task, skill=skill).first()
    if before and before.level == level:
        raise Refused(("skill", say("The task asks for {before} already.", before=before)))
    needed, _ = NeededSkill.objects.update_or_create(
        task=task, skill=skill, defaults={"level": level}
    )
    write_history(task, user, "skills", before or "", needed)
    return needed


def remove_needed(user, needed):
    write_history(needed.task, user, "skills", needed, "")
    needed.delete()
