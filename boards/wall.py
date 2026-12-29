"""What a board shows at the moment: its columns, lanes and cards."""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Exists, OuterRef, Q
from django.http import Http404

from custom.models import Status, TaskType
from people.models import User, choice_labels
from projects.access import teams_that_work
from projects.models import WORKING_ROLES
from tasks.fields import entries_of, key_of
from tasks.models import Priority, Relation, Task
from tasks.stretches import running_in
from workshop.says import word

from .models import Board, Lanes

NOBODY = "nobody"

# The field of a task that tells its lane
LANE_FIELDS = {Lanes.PERSON: "assignee", Lanes.PRIORITY: "priority", Lanes.TYPE: "type"}


@dataclass
class Cell:
    """What a column has in one lane."""

    status: Status
    limit: int | None
    count: int  # in all lanes together
    cards: list = field(default_factory=list)

    @property
    def too_many(self):
        return self.limit is not None and self.count > self.limit


@dataclass
class Lane:
    name: str  # in English, if it is a word of ours
    shown: str
    key: str  # what stands for it in the form of a task
    cells: list = field(default_factory=list)

    @property
    def count(self):
        return sum(len(cell.cards) for cell in self.cells)


class Wall:
    """One of the boards of a project, or (without a number) the one of the running stretch."""

    def __init__(self, project, pk=None):
        self.project, self.stretch = project, None
        boards = project.boards.filter(for_stretch=pk is None)
        self.board = boards.filter(pk=pk).first() if pk else boards.first()
        if pk and not self.board:
            raise Http404
        if pk:
            self.address = f"/p/{project.key}/boards/{pk}"
            self.name = self.board.name
            columns = self.board.columns.select_related("status")
            self.columns = [(column.status, column.limit) for column in columns]
        else:
            self.address = f"/p/{project.key}/stretch-board"
            self.stretch = running_in(project)
            self.name = self.stretch.name if self.stretch else ""
            self.board = self.board or Board(project=project, name="", for_stretch=True)
            limits = (
                dict(self.board.columns.values_list("status", "limit")) if self.board.pk else {}
            )
            self.columns = [(status, limits.get(status.pk)) for status in Status.objects.all()]
        self.statuses = [status for status, _ in self.columns]
        self.lane_field = LANE_FIELDS.get(self.board.lanes)

    @property
    def is_there(self):
        return self.stretch is not None or not self.board.for_stretch

    def tasks(self):
        tasks = Task.objects.filter(project=self.project, status__in=self.statuses)
        return tasks.filter(stretch=self.stretch) if self.board.for_stretch else tasks

    def lane_of(self, task):
        return entries_of(task)[self.lane_field] if self.lane_field else ""

    def lanes(self):
        """All lanes with all their cards. Without lanes, a single one."""
        blockers = Relation.objects.filter(
            second=OuterRef("pk"), kind=Relation.Kind.BLOCKS, first__status__closed=False
        )
        cards = self.tasks().for_list().annotate(is_blocked=Exists(blockers))
        cards = list(cards.select_related("stretch", "parent").order_by("board_place", "pk"))
        counts, cells = defaultdict(int), defaultdict(list)
        for card in cards:
            counts[card.status_id] += 1
            cells[self.lane_of(card), card.status_id].append(card)
        lanes = [Lane(name, shown, key) for key, name, shown in self._lane_names(cards)]
        for lane in lanes:
            lane.cells = [
                Cell(status, limit, counts[status.pk], cells[lane.key, status.pk])
                for status, limit in self.columns
            ]
        return lanes

    def _lane_names(self, cards):
        """[(key, name, how it is shown)] Also of lanes without cards, so that one can be dragged there."""
        if self.lane_field == "assignee":
            workers = Q(
                is_active=True,
                member_of__project=self.project,
                member_of__role__in=WORKING_ROLES,
            )
            present = Q(pk__in={card.assignee_id for card in cards if card.assignee_id})
            people = User.objects.filter(workers | present).distinct()
            teams = {team: None for team in teams_that_work([self.project.pk])[self.project.pk]}
            teams |= {card.team: None for card in cards if card.team}
            labels = choice_labels(people)
            for person in people:  # somebody could be called like that
                if labels[person.pk] == NOBODY:
                    labels[person.pk] = f"{person.name} ({person.email})"
            lanes = [(str(pk), label, label) for pk, label in labels.items()]
            lanes += [
                (key_of(team), f"Team {team.name}", str(team))
                for team in sorted(teams, key=lambda t: t.name)
            ]
            return [*lanes, ("", NOBODY, word(NOBODY))]
        if self.lane_field == "priority":  # what is urgent at the top
            return [(name, name, word(name)) for name in reversed(Priority.values)]
        if self.lane_field == "type":
            present = {card.type_id for card in cards}
            types = TaskType.objects.exclude(~Q(pk__in=present) & Q(unused_in=self.project))
            return [(kind.name, kind.name, kind.shown) for kind in types]
        return [("", "", "")]
