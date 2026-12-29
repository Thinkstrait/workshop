"""Templates, copying projects and putting a part into a project"""

import re
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile

from boards.models import Board
from custom.models import Field
from documents.models import Folder
from inbox.models import Message
from people.models import Team
from projects.models import Holiday, Project
from tasks.models import Milestone, Relation, Task
from wiki.models import Page

from .test_structure import StructureTest

ALL = {f"with_{part}": "on" for part in
       ("tasks", "milestones", "boards", "members", "folders", "pages")}  # fmt: skip


def tags(answer, testid):
    """The attributes of each element with this data-testid, as [{name: value}]"""
    found = re.findall(rf'<\w+[^>]*data-testid="{testid}"[^>]*>', answer.content.decode())
    return [dict(re.findall(r'([\w-]+)="([^"]*)"', tag)) | {"tag": tag} for tag in found]


class TemplateTest(StructureTest):
    def setUp(self):
        super().setUp()
        Project.objects.update(works_on="12345")

    def mark(self, key="HALL", ticked=True):
        Project.objects.filter(key=key).update(is_template=ticked)

    def copy(self, status=302, client=None, parts=ALL, **fields):
        entries = {"source": "HALL", "name": "Barn", "key": "BARN", "first_day": "2027-09-06"}
        answer = (client or self.admin).post("/copy-project", entries | parts | fields)
        self.assertEqual(answer.status_code, status, self.error(answer))
        return answer

    def project(self, key):
        return Project.objects.get(key=key)

    def task(self, key, title):
        return Task.objects.get(project__key=key, title=title)


class CopyTest(TemplateTest):
    def test_days(self):
        # 2027-05-03 is a Monday
        self.new_task(title="First", start="2027-05-05", due="2027-05-06")
        self.new_task(title="Long", start="2027-05-07", due="2027-05-11")  # Friday to Tuesday
        self.new_task(title="End", due="2027-05-12")
        self.new_task(title="Never")
        milestone = Milestone.objects.create(project=self.hall, name="Shell", day=date(2027, 5, 15))
        Holiday.objects.create(day=date(2027, 9, 8), name="Local")
        self.copy(first_day="2027-09-07")  # a Tuesday: a day earlier in the week than before
        first, long, end, never = Task.objects.filter(project__key="BARN").order_by("pk")
        self.assertEqual((str(first.start), str(first.due)), ("2027-09-07", "2027-09-09"))
        self.assertEqual(first.length, 2)
        # Friday is a Thursday now, and it takes three working days as before
        self.assertEqual((str(long.start), str(long.due)), ("2027-09-09", "2027-09-13"))
        self.assertEqual((end.start, str(end.due)), (None, "2027-09-14"))
        self.assertEqual((never.start, never.due), (None, None))
        copy = Milestone.objects.get(project__key="BARN")
        self.assertEqual((copy.name, str(copy.day)), ("Shell", "2027-09-17"))
        self.assertNotEqual(copy.pk, milestone.pk)
        self.assertEqual(milestone.day, date(2027, 5, 15))

    def test_a_milestone_can_be_the_earliest_and_a_free_first_day(self):
        self.new_task(title="One", start="2027-05-05", due="2027-05-05")
        Milestone.objects.create(project=self.hall, name="Start", day=date(2027, 5, 3))
        self.copy(first_day="2027-09-04")  # a Saturday
        self.assertEqual(str(Milestone.objects.get(project__key="BARN").day), "2027-09-04")
        self.assertEqual(str(self.task("BARN", "One").start), "2027-09-06")
        self.copy(first_day="2027-09-04", key="SHED", parts=ALL | {"with_milestones": ""})
        self.assertEqual(str(self.task("SHED", "One").start), "2027-09-06")
        self.assertFalse(Milestone.objects.filter(project__key="SHED").exists())

    def test_tasks_with_everything(self):
        own = Field.objects.create(name="Colour", kind="text")
        own.projects.add(self.hall)
        milestone = Milestone.objects.create(project=self.hall, name="Shell", day=date(2027, 6, 15))
        top = self.new_task(title="Top", description="Do it", milestone=milestone.pk)
        low = self.new_task(
            title="Low", parent=top.pk, start="2027-05-03", due="2027-05-04", estimate="4",
            assignee=self.user("wim").pk, **{own.key: "red"},
        )  # fmt: skip
        after = self.new_task(title="After", start="2027-05-05", due="2027-05-05", points="5")
        self.linked(after, "follows", low)
        self.wim.post(f"/t/{low.pk}/checks", {"check_text": "Ladder"})
        low.checklist.update(checked=True)
        self.wim.post(f"/t/{low.pk}/comments", {"comment": "Hello"})
        self.wim.post(f"/t/{low.pk}/hours", {"day": "2026-01-05", "time": "1", "work_kind": 1})
        self.change(Task.objects.get(pk=low.pk), status="in progress", percent=40)
        Message.objects.all().delete()
        self.copy()
        top2, low2, after2 = (self.task("BARN", name) for name in ("Top", "Low", "After"))
        self.assertEqual((low2.parent, top2.parent), (top2, None))
        self.assertEqual((low2.status.name, low2.percent, top2.percent), ("new", 0, 0))
        self.assertEqual((low2.estimate, top2.estimate, after2.points), (4, 4, 5))
        self.assertEqual(str(top2.start), "2027-09-06")
        self.assertEqual(top2.milestone.project.key, "BARN")
        self.assertEqual([(p.text, p.checked) for p in low2.checklist.all()], [("Ladder", False)])
        self.assertEqual(low2.values.get(field=own).raw, "red")
        self.assertIn("Colour", self.admin.get(f"/t/{low2.pk}").content.decode())
        relation = Relation.objects.get(second=after2)
        self.assertEqual((relation.first, relation.kind), (low2, "follows"))
        self.assertFalse(low2.comments.exists() or low2.hours.exists() or low2.changes.exists())
        self.assertFalse(top2.changes.exists())
        self.assertEqual(low2.assignee.name, "wim")
        told = Message.objects.filter(user=self.user("wim"), project=low2.project)
        self.assertEqual(
            sorted(told.values_list("reason", flat=True)), ["given to me", "new project"]
        )

    def test_people(self):
        self.join(self.hall, "guest", "worker")
        team = Team.objects.create(name="Roofers", lead=self.user("wim"))
        team.people.add(self.user("wim"))
        for name in ("wim", "guest"):
            self.new_task(title=name, assignee=self.user(name).pk)
        self.new_task(title="team", assignee=f"team-{team.pk}")
        self.user("guest").set_locked(True)
        self.copy()
        self.assertEqual(self.task("BARN", "wim").assignee, self.user("wim"))
        self.assertIsNone(self.task("BARN", "guest").assignee)
        self.assertEqual(self.task("BARN", "team").team, team)
        roles = dict(self.project("BARN").members.values_list("user__name", "role"))
        self.assertEqual(roles, {"wim": "worker", "rita": "reader", "guest": "worker"})
        self.copy(key="SHED", parts=ALL | {"with_members": ""})
        self.assertFalse(self.project("SHED").members.exists())
        self.assertIsNone(self.task("SHED", "wim").assignee)
        self.assertIsNone(self.task("SHED", "team").team)

    def test_the_rest(self):
        self.join(self.hall, "wim", "manager")
        self.wim.post(
            "/p/HALL/boards", {"name": "Wall", "statuses": "new, done", "lanes": "person"}
        )
        self.assertTrue(Board.objects.filter(project=self.hall).exists())
        plans = Folder.objects.create(project=self.hall, name="Plans", managers_only=True)
        Folder.objects.create(project=self.hall, name="Old", parent=plans)
        self.wim.post("/p/HALL/new-page", {"title": "Safety", "text": "Mind {{Rules}}"})
        above = Page.objects.get(title="Safety")
        self.wim.post(
            "/p/HALL/new-page", {"title": "Rules", "text": "[[Safety]]", "under": above.title}
        )
        rules = Page.objects.get(title="Rules")
        picture = SimpleUploadedFile("a b.txt", b"hello")
        self.wim.post(f"/p/HALL/wiki-pages/{rules.pk}/files", {"file": picture})
        Page.objects.filter(pk=rules.pk).update(protected=True)
        self.copy()
        barn = self.project("BARN")
        old, new = Board.objects.get(project=self.hall), Board.objects.get(project=barn)
        self.assertEqual((new.name, new.lanes), (old.name, old.lanes))
        self.assertEqual(
            [*new.columns.values_list("status", "limit")],
            [*old.columns.values_list("status", "limit")],
        )
        folder = Folder.objects.get(project=barn, name="Old")
        self.assertEqual((folder.parent.name, folder.parent.managers_only), ("Plans", True))
        page = Page.objects.get(project=barn, title="Rules")
        self.assertEqual((page.parent.title, page.protected, page.version), ("Safety", True, 1))
        self.assertEqual(page.files.get().file.read(), b"hello")
        self.assertNotEqual(page.files.get().file.name, rules.files.get().file.name)
        none = dict.fromkeys(ALL, "")
        self.copy(key="BARE", parts=none)
        bare = self.project("BARE")
        self.assertFalse(bare.boards.exists() or bare.folders.exists() or bare.members.exists())
        self.assertFalse(Page.objects.filter(project=bare).exists())
        self.assertEqual(bare.works_on, "12345")

    def test_words(self):
        self.mark()
        self.new_task(
            title="Roof of {building}", description="For { client }, {building} {{Page}} {}"
        )
        Milestone.objects.create(project=self.hall, name="{building} done", day=date(2027, 5, 3))
        page = self.copy(status=200)
        found = tags(page, "word")
        self.assertEqual([tag["data-word"] for tag in found], ["building", "client"])
        self.assertEqual(len(tags(page, "save")), 1)
        self.assertFalse(Project.objects.filter(key="BARN").exists())
        words = {"words_asked": "1", "word-building": "the {client} & co", "word-client": " "}
        self.assertIn("{client}", self.error(self.copy(status=422, **words)))
        self.assertFalse(Project.objects.filter(key="BARN").exists())
        self.copy(**words | {"word-client": "Ada"})
        task = Task.objects.get(project__key="BARN")
        self.assertEqual(task.title, "Roof of the {client} & co")
        self.assertEqual(task.description, "For Ada, the {client} & co {{Page}} {}")
        milestone = Milestone.objects.get(project__key="BARN")
        self.assertEqual(milestone.name, "the {client} & co done")
        # Only for what is taken over
        self.copy(key="SHED", parts=ALL | {"with_tasks": "", "with_milestones": ""})
        Task.objects.filter(pk=task.pk).update(title="x")
        self.new_task(title="{building} " + "x" * 200, client=self.admin)
        long = words | {"word-building": "y" * 199, "word-client": "Ada"}
        self.assertIn("too long", self.error(self.copy(status=422, key="LONG", **long)))
        self.assertFalse(Project.objects.filter(key="LONG").exists())

    def test_refusals(self):
        self.copy(status=403, client=self.wim)
        self.assertEqual(self.wim.get("/copy-project").status_code, 403)
        for fields, word in (
            ({"key": "HALL"}, "already"), ({"key": "1x"}, "key"), ({"name": ""}, "name"),
            ({"first_day": ""}, "first day"), ({"source": "NONE"}, "Choose"),
        ):  # fmt: skip
            self.assertIn(word, self.error(self.copy(status=422, **fields)))
        self.new_task(title="Late", start="9999-12-01")
        self.new_task(title="Early", start="2027-05-03")
        self.assertIn("calendar", self.error(self.copy(status=422)))
        self.assertFalse(Project.objects.filter(key="BARN").exists())

    def test_the_form(self):
        self.mark()
        page = self.admin.get("/copy-project?source=HALL")
        for name in ALL:
            self.assertIn("checked", tags(page, name.replace("_", "-"))[0]["tag"])
        self.assertIn('value="HALL" selected', page.content.decode())
        self.assertIn('value="ROOF"', page.content.decode())


class ListsTest(TemplateTest):
    def test_only_the_administrator_marks_it(self):
        self.join(self.hall, "wim", "manager")
        entries = {"name": "Town hall", "public": "on", "tax": "19", "version": 1, "days_shown": "1",
                   "works_on": ["1", "2"], "template_shown": "1"}  # fmt: skip
        self.assertFalse(tags(self.wim.get("/p/HALL/settings"), "template"))
        self.wim.post("/p/HALL/settings", entries | {"template": "on"})
        self.assertFalse(self.project("HALL").is_template)
        self.assertTrue(tags(self.admin.get("/p/HALL/settings"), "template"))
        self.admin.post("/p/HALL/settings", entries | {"version": 2, "template": "on"})
        self.assertTrue(self.project("HALL").is_template)
        self.wim.post("/p/HALL/settings", entries | {"version": 3})
        self.assertTrue(self.project("HALL").is_template)
        self.admin.post("/p/HALL/settings", entries | {"version": 4})
        self.assertFalse(self.project("HALL").is_template)

    def test_it_is_in_no_list(self):
        wim = self.user("wim").pk
        task = self.new_task(title="Scaffold", assignee=wim, start="2020-01-01", due="2027-05-07",
                             estimate="8")  # fmt: skip
        self.wim.post(f"/t/{task.pk}/hours", {"day": "2026-01-05", "time": "7:07", "work_kind": 1})
        self.wim.post("/p/HALL/new-page", {"title": "Scaffold page", "text": "x"})
        pages = (
            "/projects", "/tasks", "/search?search=Scaffold", "/my-tasks", "/timeline", "/activity",
            "/calendar?month=2027-05", f"/workload/{wim}/2027-05-03", "/hours?rows=project&across=person",
            "/tasks?search=Scaffold", "/money", "/new-project",
        )  # fmt: skip
        there = [page for page in pages if self._mentions(page)]
        self.assertEqual(set(pages) - set(there), {"/money", "/new-project"} - set(there))
        Message.objects.all().delete()
        self.mark()
        self.assertEqual([page for page in pages if self._mentions(page)], [])
        self.admin.get("/daily?day=2027-05-06")
        self.assertFalse(Message.objects.exists())
        rows = tags(self.wim.get("/templates"), "template-row")
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.wim.get("/p/HALL").status_code, 200)
        self.assertEqual(self.wim.get(f"/t/{task.pk}").status_code, 200)
        self.assertIn("Scaffold", self.wim.get("/p/HALL/tasks").content.decode())
        self.new_task(title="Another", assignee=wim, client=self.admin)
        self.assertFalse(Message.objects.exists())

    def _mentions(self, page):
        client = self.admin if page.startswith(("/money", "/new-project", "/hours")) else self.wim
        text = client.get(page).content.decode()
        return any(word in text for word in ("Town hall", "Scaffold<", "Scaffold page", "7:07"))


class InsertTest(TemplateTest):
    def setUp(self):
        super().setUp()
        self.join(self.roof, "wim", "manager")
        top = self.new_task(title="Scaffold {place}", client=self.wim)
        for number, name in enumerate(("Order", "Build", "Remove")):
            self.new_task(title=name, parent=top.pk, start=f"2027-05-0{number + 3}",
                          due=f"2027-05-0{number + 3}", assignee=self.user("wim").pk)  # fmt: skip
        self.mark()
        self.join(self.hall, "wim", "reader")
        self.house = self.new_task("ROOF", title="House")

    def insert(self, status=302, client=None, **fields):
        entries = {"source": "HALL", "under": self.house.pk, "first_day": "2027-09-03",
                   "words_asked": "1", "word-place": "north"}  # fmt: skip
        answer = (client or self.wim).post("/p/ROOF/insert", entries | fields)
        self.assertEqual(answer.status_code, status, self.error(answer))
        return answer

    def test_under_a_task(self):
        answer = self.insert()
        self.assertRedirects(answer, f"/t/{self.house.pk}")
        top = self.task("ROOF", "Scaffold north")
        self.assertEqual(top.parent, self.house)
        days = [str(t.start) for t in top.subtasks.all()]
        self.assertEqual(days, ["2027-09-03", "2027-09-06", "2027-09-06"])  # over the weekend
        self.house.refresh_from_db()
        self.assertEqual((str(self.house.start), str(self.house.due)), ("2027-09-03", "2027-09-06"))
        self.assertEqual(self.house.version, 2)
        self.assertEqual(self.task("ROOF", "Build").assignee.name, "wim")

    def test_at_the_top_and_asked(self):
        page = self.wim.post(
            "/p/ROOF/insert", {"source": "HALL", "under": "", "first_day": "2027-09-06"}
        )
        self.assertEqual([tag["data-word"] for tag in tags(page, "word")], ["place"])
        self.assertRedirects(self.insert(under=""), "/p/ROOF/tasks")
        self.assertIsNone(self.task("ROOF", "Scaffold north").parent)

    def test_refusals(self):
        self.insert(status=403, client=self.rita)
        self.assertIn("no task", self.error(self.insert(status=422, under=99999)))
        inside = Task.objects.filter(project=self.hall).first()
        self.assertIn("no task", self.error(self.insert(status=422, under=inside.pk)))
        self.assertIn("Choose", self.error(self.insert(status=422, source="ROOF")))
        self.change(self.house, status="done")
        self.assertIn("is done", self.error(self.insert(status=422)))
        self.assertEqual(Task.objects.filter(project=self.roof).count(), 1)
        milestone = Milestone.objects.create(project=self.roof, name="M", day=date(2027, 9, 3))
        other = self.new_task("ROOF", title="Other", milestone=milestone.pk)
        self.assertIn("would end after", self.error(self.insert(status=422, under=other.pk)))
