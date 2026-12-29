"""Whom one can choose: for something to do, or to present a point."""

from dataclasses import dataclass

from django import forms
from django.db.models import Q

from people.models import User, choice_labels
from workshop.says import later, say

GUEST = "guest:"


@dataclass(frozen=True)
class Who:
    """A person with an account, or a guest with only a name, or nobody"""

    user: User | None = None
    guest: str = ""

    @property
    def value(self):
        return str(self.user.pk) if self.user else f"{GUEST}{self.guest}" if self.guest else ""


def members_of(project, also=()):
    """The people of a project who can sign in, and the numbers of others who stay possible"""
    of_project = Q(is_active=True, pk__in=project.members.values("user"))
    return User.objects.filter(of_project | Q(pk__in=also))


class WhoField(forms.ChoiceField):
    """Those who take part, and below them the others of the project."""

    def __init__(self, label):
        super().__init__(
            label=label,
            required=False,
            error_messages={
                "invalid_choice": later("{label}: choose somebody from the list.", label=label)
            },
        )

    def offer(self, meeting, participants, now=None):
        """now: a Who that stays possible in any case"""
        taking = [one for one in participants if one.user_id]
        guests = dict.fromkeys(one.guest for one in participants if one.guest)
        also = {one.user_id for one in taking} | ({now.user.pk} if now and now.user else set())
        if now and now.guest:
            guests[now.guest] = None
        people = list(members_of(meeting.project, also))
        labels, here = choice_labels(people), {one.user_id for one in taking}
        self.found = {str(one.pk): Who(user=one) for one in people}
        self.found |= {f"{GUEST}{name}": Who(guest=name) for name in guests}
        present = [(str(one.pk), labels[one.pk]) for one in people if one.pk in here]
        present += [(f"{GUEST}{name}", name) for name in guests]
        others = [(str(one.pk), labels[one.pk]) for one in people if one.pk not in here]
        self.choices = [
            ("", say("— nobody —")),
            *([(say("Take part"), present)] if present else []),
            *([(say("Others in the project"), others)] if others else []),
        ]

    def clean(self, value):
        return self.found.get(super().clean(value), Who())
