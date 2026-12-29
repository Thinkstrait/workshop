"""Projects in the archive: everybody reads them, nobody changes them"""

import re
from datetime import date

from django.urls import get_resolver

from documents.models import Document
from hours.models import Clock, Entry, Month
from inbox.models import Message
from money.models import Cost
from people.models import Team
from projects.models import Project
from tasks.models import Milestone, Relation, Task
from topics.models import Topic

from .test_structure import StructureTest


class ArchiveTest(StructureTest):
    def setUp(self):
        super().setUp()
        self.join(self.roof, "wim", "manager")

    def put_away(self, key="ROOF", client=None):
        return (client or self.wim).post(f"/p/{key}/archive")

    def archived(self, key="ROOF"):
        self.assertRedirects(self.put_away(key), f"/p/{key}")

    def is_there(self, key="ROOF"):
        return Project.objects.get(key=key).archived

    def hours(self, task, day="2026-01-05"):
        answer = self.wim.post(f"/t/{task.pk}/hours", {"day": day, "time": "1", "work_kind": 1})
        self.assertEqual(answer.status_code, 302, self.error(answer))


class RulesTest(ArchiveTest):
    def test_who_and_what(self):
        self.refuse(self.put_away(client=self.rita), "manager", status=403)
        self.join(self.hall, "wim", "manager")
        self.refuse(self.put_away("HALL"), "still open: Roof (ROOF)")
        self.archived()
        self.archived("HALL")
        self.assertEqual(self.wim.post("/archive/ROOF/bring-back").status_code, 403)
        self.refuse(self.admin.post("/archive/ROOF/bring-back"), "Bring that back first")
        self.assertRedirects(self.admin.post("/archive/HALL/bring-back"), "/p/HALL")
        self.assertRedirects(self.admin.post("/archive/ROOF/bring-back"), "/p/ROOF")
        self.assertFalse(self.is_there() or self.is_there("HALL"))
        Project.objects.filter(key="ROOF").update(is_template=True)
        self.archived("HALL")  # a template isn't open work

    def test_a_hidden_project_inside_is_not_named(self):
        self.join(self.hall, "guest", "manager")
        Project.objects.create(key="SEC", name="Secret", parent=self.hall)
        page = self.put_away("HALL", self.guest)
        self.refuse(page, "that you can't see")
        self.assertNotIn("Secret", page.content.decode())

    def test_hours(self):
        task = self.new_task("ROOF")
        self.hours(task)
        self.refuse(self.put_away(), "approved yet: wim (January 2026)")
        month = Month.objects.create(
            user=self.user("wim"), first=date(2026, 1, 1), handed_in_at="2026-02-01T00:00Z"
        )
        self.refuse(self.put_away(), "approved yet")
        month.approved_at = month.handed_in_at
        month.save()
        self.archived()

    def test_clocks(self):
        task = self.new_task("ROOF")
        self.wim.post(f"/t/{task.pk}/clock")
        self.assertTrue(Clock.objects.exists())
        self.put_away()
        self.assertFalse(Clock.objects.exists())
        self.assertEqual(Entry.objects.get().minutes, 1)
        self.assertIn("The clock of wim", self.wim.get("/p/ROOF").content.decode())

    def test_a_clock_stays_when_it_is_refused(self):
        self.join(self.hall, "wim", "manager")
        self.wim.post(f"/t/{self.new_task().pk}/clock")
        self.refuse(self.put_away("HALL"), "still open")
        self.assertTrue(Clock.objects.exists())


class ReadingTest(ArchiveTest):
    def setUp(self):
        super().setUp()
        self.milestone = Milestone.objects.create(
            project=self.roof, name="Shell", day=date(2027, 6, 1), amount=500
        )
        self.task = self.new_task("ROOF", title="Gutter", assignee=self.user("wim").pk,
                                  start="2027-05-03", due="2027-05-04", estimate="8")  # fmt: skip
        self.wim.post(f"/t/{self.task.pk}/comments", {"comment": "Hello"})
        self.topic = Topic.objects.create(
            project=self.roof, title="Q", text="t", author=self.user("wim")
        )
        Cost.objects.create(project=self.roof, day=date(2027, 5, 3), text="Wood", kind="material",
                            amount=1, price=100, unit="m")  # fmt: skip
        Document.objects.create(project=self.roof, title="Plan")
        self.archived()

    def test_everything_can_be_read(self):
        task, pk = self.task.pk, self.milestone.pk
        pages = ["", "/tasks", "/timeline", "/roadmap", "/calendar", "/boards", "/stretches",
                 "/documents", "/wiki", "/meetings", "/decisions", "/topics", "/activity", "/members",
                 "/tasks.csv", "/bin"]  # fmt: skip
        managers = ["/costs", "/budget", "/settings", "/task-bin", "/bin"]
        pages = [f"/p/ROOF{page}" for page in pages[:-1]] + [f"/t/{task}", f"/m/{pk}", f"/m/{pk}/done",
                 f"/p/ROOF/topics/{self.topic.pk}"]  # fmt: skip
        for page in pages:
            for client in (self.wim, self.rita, self.admin):
                answer = client.get(page)
                self.assertEqual(answer.status_code, 200, page)
                self._changes_nothing(answer, page)
        for page in managers:
            answer = self.wim.get(f"/p/ROOF{page}")
            self.assertEqual(answer.status_code, 200, page)
            self._changes_nothing(answer, page)
            self.assertEqual(self.rita.get(f"/p/ROOF{page}").status_code, 403, page)
        self.assertIn("Wood", self.wim.get("/p/ROOF/costs").content.decode())
        self.assertIn("500 €", self.wim.get("/p/ROOF/roadmap").content.decode())
        self.assertEqual(self.guest.get("/p/ROOF").status_code, 404)

    def _changes_nothing(self, answer, page):
        """There is no form that would only lead to a refusal."""
        if not answer["Content-Type"].startswith("text/html"):
            return
        text = answer.content.decode()
        text = text[text.index("<main") :]
        forms = re.findall(r'<form method="post"[^>]*>', text)
        forms = [
            form
            for form in forms
            if not form.startswith(
                '<form method="post" novalidate autocomplete="off" class="card medium"'
            )
            or page != "/settings"
        ]
        self.assertEqual(forms, [], page)
        self.assertNotIn("/new-task", text, page)

    def test_nothing_can_be_changed(self):
        """Every address that belongs to a project and takes something refuses it."""
        values = {
            "p": {"key": "ROOF"}, "t": {"number": self.task.pk}, "m": {"pk": self.milestone.pk},
            "d": {"number": Document.objects.get().pk},
        }  # fmt: skip
        count = 0
        for pattern in get_resolver().url_patterns:
            route = str(pattern.pattern)
            if (begin := route.split("/")[0]) not in values:
                continue
            names = {**{name: 1 for name in ("pk", "number", "reply", "root", "file", "version", "task")},
                     "title": "x", **values[begin]}  # fmt: skip
            address = "/" + re.sub(r"<\w+:(\w+)>", lambda m: str(names[m[1]]), route)
            for client in (self.admin, self.wim):
                answer = client.post(address, {})
                self.assertEqual(answer.status_code, 403, address)
                self.assertIn("archive", self.error(answer), address)
            self.assertIn(self.guest.post(address, {}).status_code, (404, 405), address)
            count += 1
        self.assertGreater(count, 80)

    def test_other_ways(self):
        """What is changed from pages that don't belong to the project"""
        other = self.new_task(title="Other")
        self.refuse(self.relate(other, "blocks", self.task), "can't change", status=403)
        before = Task.objects.get(pk=self.task.pk).version
        self.wim.post("/tasks/change", {"pick": self.task.pk, "set_priority": "high"})
        self.wim.post("/calendar/move", {"number": self.task.pk, "by": "1"})
        sheet = {f"cell-{self.task.pk}-2026-01-05": "2", "do": "save"}
        self.refuse(self.wim.post("/week?day=2026-01-05", sheet), "is in the archive")
        self.assertFalse(Entry.objects.exists())
        task = Task.objects.get(pk=self.task.pk)
        self.assertEqual((task.version, task.priority), (before, "normal"))
        self.refuse(
            self.wim.post("/week?day=2026-01-05", {"task_number": task.pk, "do": "add-row"}),
            "is in the archive",
        )

    def test_gone_from_lists_and_choices(self):
        for page in ("/projects", "/tasks", "/my-tasks", "/timeline", "/week?day=2027-05-03",
                     "/calendar?month=2027-05", f"/workload/{self.user('wim').pk}/2027-05-03",
                     "/inbox", "/inbox-settings"):  # fmt: skip
            text = self.wim.get(page).content.decode()
            self.assertNotIn("Gutter<", text, page)
            self.assertNotRegex(text, r'value="ROOF"|/p/ROOF"', page)
        for page in ("/new-project", "/rates", "/notices"):
            self.assertNotIn('value="ROOF"', self.admin.get(page).content.decode(), page)
        self.assertIn("Gutter", self.wim.get("/search?search=Gutter").content.decode())
        self.assertIn('data-testid="project-row"', self.wim.get("/archive").content.decode())
        self.assertNotIn("bring-back", self.wim.get("/archive").content.decode())
        self.assertIn('data-testid="bring-back"', self.admin.get("/archive").content.decode())
        self.assertNotIn("ROOF", self.guest.get("/archive").content.decode())
        Message.objects.all().delete()
        self.admin.get("/daily?day=2027-05-10")
        self.assertFalse(Message.objects.exists())

    def test_watching_and_comments(self):
        comment = self.task.comments.get()
        for address in ("watch", "unwatch", f"comments/{comment.pk}"):
            self.refuse(self.wim.post(f"/t/{self.task.pk}/{address}"), "archive", status=403)
        self.assertEqual(self.wim.get(f"/t/{self.task.pk}/comments/{comment.pk}").status_code, 403)


class TogetherTest(ArchiveTest):
    def test_what_hangs_together_with_it(self):
        blocker = self.new_task("ROOF", title="Blocker")
        first = self.new_task(title="First", start="2027-05-03", due="2027-05-04")
        after = self.new_task("ROOF", title="After", start="2027-05-05", due="2027-05-06")
        self.linked(first, "blocked by", blocker)
        self.linked(after, "follows", first)
        self.refuse(self.edit(first, status="done"), "Blocker")
        self.archived()
        self.change(first, due="2027-05-20")
        after.refresh_from_db()
        self.assertEqual(str(after.start), "2027-05-05")  # what is in the archive doesn't move
        self.change(first, status="done")
        relation = Relation.objects.get(first=blocker)
        self.assertRedirects(
            self.wim.post(f"/t/{first.pk}/relations/{relation.pk}/remove"),
            f"/t/{first.pk}#dependencies", fetch_redirect_response=False,
        )  # fmt: skip

    def test_a_team_in_it(self):
        team = Team.objects.create(name="Roofers", lead=self.user("wim"))
        team.people.add(self.user("wim"))
        task = self.new_task("ROOF", title="Gutter", assignee=f"team-{team.pk}")
        self.assertIn("Gutter", self.wim.get("/my-tasks").content.decode())
        self.archived()
        self.assertNotIn("Gutter", self.wim.get("/my-tasks").content.decode())
        self.assertEqual(self.wim.post(f"/t/{task.pk}/take").status_code, 403)
