"""The bin for tasks: what is deleted can be brought back for 30 days, with everything"""

import json
from datetime import UTC, date, datetime
from itertools import permutations
from pathlib import Path
from unittest.mock import patch

from django.apps import apps
from django.core import serializers
from django.core.files.uploadedfile import SimpleUploadedFile

from custom.models import Field, TaskType
from documents.models import Document
from projects.models import Project
from tasks import bin
from tasks.models import BinnedTask, Milestone, Relation, Task
from tasks.services import delete_task
from things.models import Reservation, Thing

from .test_rules import FILES
from .test_structure import StructureTest, day


class BinTest(StructureTest):
    now = datetime(2027, 5, 3, 12, tzinfo=UTC)

    def setUp(self):
        clock = patch("django.utils.timezone.now", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        super().setUp()
        self.join(self.hall, "wim", "manager")

    def delete(self, *tasks):
        for task in tasks:
            answer = self.wim.post(f"/t/{task.pk}/delete")
            self.assertEqual(answer.status_code, 302, self.error(answer))
            self.assertFalse(Task.objects.filter(pk=task.pk).exists())

    def back(self, *tasks, client=None):
        """Returns the page of the last one"""
        for task in tasks:
            binned = BinnedTask.objects.get(number=task.pk)
            answer = (client or self.wim).post(f"/p/HALL/task-bin/{binned.pk}/bring-back")
            self.assertRedirects(answer, f"/t/{task.pk}", fetch_redirect_response=False)
        return self.wim.get(answer.url).content.decode()

    def rows(self):
        return self.on_page("/p/HALL/task-bin", "bin-row")

    def parent(self, task):
        return Task.objects.get(pk=task.pk).parent

    def everything(self):
        """{kind of row: the rows}, of all that belongs to tasks, except for the history"""
        found = {}
        for model in apps.get_models():
            label = model._meta.label
            if label in {
                "tasks.BinnedTask", "tasks.Change", "tasks.Trace", "sessions.Session", "wiki.Link",
            }:  # fmt: skip
                continue
            found[label] = json.loads(serializers.serialize("json", model.objects.order_by("pk")))
        for task in found["tasks.Task"]:
            for name in ("version", "length"):  # the length doesn't count if there are subtasks
                del task["fields"][name]
        return found


class BackTest(BinTest):
    maxDiff = 3000

    def test_with_everything(self):
        own = Field.objects.create(name="Colour", kind="text")
        above = self.new_task(title="Above")
        before = self.new_task(title="Before", start=day(3), due=day(4))
        task = self.new_task(
            title="Gutter",
            parent=above.pk,
            start=day(10),
            due=day(12),
            points="3",
            **{own.key: "red"},
        )
        self.linked(task, "blocked by", before)
        self.linked(task, "follows", before, gap="1")
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "Wet"})
        self.wim.post(f"/t/{task.pk}/checks", {"check_text": "Ladder"})
        self.wim.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile("a.txt", b"abc")})
        self.rita.post(f"/t/{task.pk}/watch")
        self.admin.post("/things", {"name": "crane", "how_many": "1"})
        self.wim.post(
            f"/t/{task.pk}/reservations", {"thing": Thing.objects.get().pk, "from": day(10)}
        )
        document = Document.objects.create(project=self.hall, title="Plan")
        document.tasks.add(task)
        self.change(task, status="in progress")
        kept, changes = self.everything(), Task.objects.get(pk=task.pk).changes.count()
        self.assertTrue(kept["things.Reservation"] and kept["tasks.Relation"])

        with self.captureOnCommitCallbacks(execute=True):
            self.delete(task)
        self.assertFalse(Relation.objects.exists() or Reservation.objects.exists())
        self.assertEqual(self.wim.get(f"/t/{task.pk}").status_code, 404)
        self.assertEqual(
            self.wim.get("/search?q=Gutter").content.decode().count(f"/t/{task.pk}"), 0
        )
        self.assertEqual(len(self.rows()), 1)
        self.assertIn("Gutter", self.rows()[0])
        self.assertIn("2027-06-02", self.rows()[0])

        self.back(task)
        self.assertEqual(self.rows(), [])
        now = self.everything()
        for label, rows in kept.items():
            self.assertEqual(now[label], rows, label)
        back = Task.objects.get(pk=task.pk)
        self.assertEqual(back.changes.count(), changes + 1)
        file = back.attachments.get()
        answer = self.wim.get(f"/t/{task.pk}/files/{file.pk}")
        self.assertEqual(b"".join(answer.streaming_content), b"abc")
        self.assertEqual(self.sums(above)[:2], (10, 12))

    def test_subtasks(self):
        top = self.new_task(title="Top")
        middle = self.new_task(title="Middle", parent=top.pk)
        subs = [self.new_task(parent=middle.pk, start=day(d), due=day(d)) for d in (3, 4, 5)]
        self.delete(middle)
        self.assertEqual({self.parent(sub) for sub in subs}, {top})
        self.change(subs[2], parent="")  # was put elsewhere meanwhile
        self.back(middle)
        self.assertEqual([self.parent(sub) for sub in subs], [middle, middle, None])
        self.assertEqual((self.days(middle), self.days(top)), ((3, 4), (3, 4)))

    def test_a_whole_tree_in_any_order(self):
        user = self.user("wim")
        fields = {"project": self.hall, "type": TaskType.objects.first(), "created_by": user}
        for gone in permutations(range(3)):
            for order in permutations(range(3)):
                BinnedTask.objects.all().delete()
                tree = [None]
                for title in ("Top", "Middle", "Low"):
                    tree.append(Task.objects.create(title=title, parent=tree[-1], **fields))
                tree = tree[1:]
                for place in gone:
                    delete_task(Task.objects.get(pk=tree[place].pk), user)
                for place in order:
                    bin.bring_back(BinnedTask.objects.get(number=tree[place].pk), user)
                found = [self.parent(task) for task in tree]
                self.assertEqual(found, [None, tree[0], tree[1]], (gone, order))

    def test_dependencies(self):
        for order in (1, -1):
            for gone in (1, -1):
                a, b = self.new_task(title="A"), self.new_task(title="B")
                self.linked(b, "blocked by", a)
                self.delete(*[a, b][::gone])
                self.back(*[a, b][::order])
                self.assertEqual(
                    Relation.objects.filter(first__in=[a, b], second__in=[a, b]).count(), 1
                )
        self.delete(a)
        self.delete(b)
        BinnedTask.objects.filter(number=a.pk).delete()
        self.back(b)  # the other one is gone for good
        self.assertFalse(Relation.objects.filter(second=b).exists())

    def test_a_dependency_that_would_be_a_circle(self):
        a, b, c = (self.new_task(title=title) for title in "ABC")
        self.linked(b, "blocked by", a)
        self.linked(c, "blocked by", b)
        self.delete(b)
        self.linked(a, "blocked by", c)
        page = self.back(b)
        self.assertIn("Without the dependency on", page)
        self.assertEqual(Relation.objects.count(), 2)

    def test_what_follows_moves(self):
        first = self.new_task(start=day(3), due=day(12))
        after = self.new_task(start=day(13), due=day(14))
        self.linked(after, "follows", first)
        self.delete(first)
        self.change(after, start=day(5), due=day(6))
        self.back(first)
        self.assertEqual(self.days(after), (13, 14))

    def test_a_parent_that_is_done(self):
        top = self.new_task(title="Top")
        sub = self.new_task(parent=top.pk)
        self.delete(sub)
        self.change(top, status="done")
        self.back(sub)
        self.assertIsNone(self.parent(sub))
        self.change(sub, status="done")
        self.delete(top)
        self.back(top)
        self.assertEqual(str(Task.objects.get(pk=top.pk).status), "done")

    def test_a_closed_milestone(self):
        shell = Milestone.objects.create(project=self.hall, name="Shell", day=date(2027, 6, 1))
        task = self.new_task(milestone=shell.pk)
        self.delete(task)
        Milestone.objects.update(closed_at=self.now)
        self.assertIn("because that is closed now", self.back(task))
        self.assertIsNone(Task.objects.get(pk=task.pk).milestone)

    def test_a_thing_that_others_have_now(self):
        self.admin.post("/things", {"name": "crane", "how_many": "1"})
        entries = {"thing": Thing.objects.get().pk, "from": day(10), "to": day(11)}
        a, b = (self.new_task(title=title, start=day(10), due=day(11)) for title in "AB")
        self.wim.post(f"/t/{a.pk}/reservations", entries)
        self.delete(a)
        self.wim.post(f"/t/{b.pk}/reservations", entries)
        self.assertIn("reserved any more", self.back(a))
        self.assertEqual(Reservation.objects.get().task, b)


class RulesTest(BinTest):
    def test_who(self):
        task = self.new_task()
        self.delete(task)
        binned = BinnedTask.objects.get()
        address = f"/p/HALL/task-bin/{binned.pk}/bring-back"
        self.assertEqual(self.rita.post(address).status_code, 403)
        self.assertNotIn("bring-back", self.rita.get("/p/HALL/task-bin").content.decode())
        self.assertEqual(self.guest.post(address).status_code, 403)
        self.assertEqual(self.wim.post(f"/p/ROOF/task-bin/{binned.pk}/bring-back").status_code, 403)
        self.assertEqual(
            self.admin.post(f"/p/ROOF/task-bin/{binned.pk}/bring-back").status_code, 404
        )
        self.assertEqual(self.wim.get(address).status_code, 405)
        Project.objects.filter(key="HALL").update(archived_at=self.now)
        self.assertEqual(self.wim.post(address).status_code, 403)
        self.assertEqual(len(self.rows()), 1)

    def test_only_for_30_days(self):
        task = self.new_task()
        self.wim.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile("a.txt", b"a")})
        file = Path(FILES) / task.attachments.get().file.name
        self.delete(task)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(bin.empty_bin(date(2027, 6, 2)), 0)
        self.assertTrue(file.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(bin.empty_bin(date(2027, 6, 3)), 1)
        self.assertFalse(file.exists())
        self.assertEqual(self.rows(), [])

    def test_numbers_are_not_used_again(self):
        task = self.new_task(title="Last")
        self.delete(task)
        other = self.new_task(title="Next")
        self.assertNotEqual(task.pk, other.pk)
        self.back(task)
