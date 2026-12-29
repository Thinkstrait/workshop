import io
import json
import re
import zipfile

from django.core.files.uploadedfile import SimpleUploadedFile

from custom.models import Field, Status, TaskType
from documents.models import Document
from hours.models import Entry
from people.models import User
from projects.models import Project
from tasks.models import Comment, Task
from tests.test_rules import RuleTest
from topics.models import Reply, Topic
from transfer.take import data_of
from wiki.models import Page


class TransferTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "wim", "manager")
        self.join(self.hall, "rita", "worker")

    def ok(self, answer):
        self.assertIn(answer.status_code, (200, 302), self.error(answer))
        self.assertIsNone(self.error(answer))
        return answer

    def fill(self):
        """A project with something of everything"""
        self.new_task("ROOF", title="So that the numbers differ")
        self.ok(
            self.admin.post("/fields", {"name": "Colour", "kind": "choice", "entries": "red\nblue"})
        )
        colour = Field.objects.get(name="Colour")
        self.ok(self.admin.post("/types", {"name": "Bug"}))
        self.ok(self.admin.post("/statuses", {"name": "tested"}))
        self.a = self.new_task(title="Gutter", assignee=self.user("rita").pk, due="2027-05-14")
        self.b = self.new_task(
            title="Bug", type="Bug", description=f"see #{self.a.pk}, [x](/t/{self.a.pk}), #1"
        )
        self.c = self.new_task(title="Kid", parent=self.b.pk)
        a = self.a.pk
        colour.values.filter(task=self.a).update(raw=colour.entries.get(name="blue").raw)
        self.ok(self.wim.post(f"/t/{a}/comments", {"comment": f"like #{self.c.pk}"}))
        self.ok(self.wim.post(f"/t/{a}/relations", {"relation": "blocks", "other": self.b.pk}))
        self.ok(self.wim.post(f"/t/{a}/checks", {"check_text": "Ladder"}))
        self.ok(self.wim.post(f"/t/{a}/files", {"file": SimpleUploadedFile("a.txt", b"attached")}))
        self.ok(
            self.rita.post(f"/t/{a}/hours", {"day": "2026-05-14", "time": "2:00", "work_kind": 2})
        )
        self.ok(self.wim.post("/p/HALL/new-page", {"title": "Mortar", "text": f"for #{self.b.pk}"}))
        self.ok(self.wim.post("/p/HALL/new-page", {"title": "Sand", "text": "[[Mortar]]"}))
        self.ok(self.wim.post("/p/HALL/documents/folders", {"folder_name": "Plans"}))
        folder = self.hall.folders.get().pk
        entries = {"title": "Plan", "kind": "other", "file": SimpleUploadedFile("p.txt", b"plan")}
        self.ok(self.wim.post(f"/p/HALL/documents/{folder}/files", entries))
        document = Document.objects.get().pk
        self.ok(self.wim.post(f"/d/{document}/tasks", {"task_number": a}))
        self.ok(self.wim.post("/p/HALL/topics", {"title": "Talk", "text": f"about #{a}"}))
        topic = f"/p/HALL/topics/{Topic.objects.get().pk}/replies"
        self.ok(self.rita.post(topic, {"reply": f"in [it](/d/{document})"}))
        self.ok(
            self.wim.post(
                "/p/HALL/boards", {"name": "Wall", "statuses": "new, done", "lanes": "none"}
            )
        )
        self.ok(self.wim.post("/p/HALL/milestones", {"name": "Roof on", "day": "2027-06-01"}))
        self.ok(self.wim.post("/p/HALL/plans", {"plan_name": "Contract"}))

    def take(self, key="HALL"):
        answer = self.wim.get(f"/p/{key}/take-out/zip")
        self.assertEqual(answer.status_code, 200)
        return b"".join(answer)

    def bring(self, content, key="NEW", name="New", client=None):
        entries = {"key": key, "name": name, "file": SimpleUploadedFile("x.zip", content)}
        return (client or self.admin).post("/bring-in", entries)

    def elsewhere(self):
        """As if this was another server, on which only the administrator and wim have an account"""
        for name in ("rita", "guest"):
            User.objects.filter(name=name).update(
                email=f"other-{name}@example.org", name=f"other {name}"
            )


class RoundTripTest(TransferTest):
    def test_everything_arrives(self):
        self.fill()
        self.assertRedirects(self.bring(self.take()), "/p/NEW")
        old, new = (data_of(Project.objects.get(key=key))[0] for key in ("HALL", "NEW"))
        for name in ("members", "people", "teams", "work_kinds", "statuses", "types", "fields"):
            self.assertEqual(new[name], old[name], name)
        # The numbers are others, so they are replaced by the place in the list.
        self.assertEqual(self.without_numbers(new), self.without_numbers(old))
        for kind in ("tasks.Task", "tasks.Relation", "tasks.Attachment", "wiki.Page", "topics.Reply",
                     "documents.Version", "hours.Entry", "boards.Column", "tasks.PlannedTask"):  # fmt: skip
            self.assertTrue(new["rows"][kind], kind)

    def without_numbers(self, data):
        models = {"parent", "task", "first", "second", "page", "folder", "document", "version", "topic",
                  "board", "plan", "project", "number", "milestone", "source", "solution"}  # fmt: skip
        text = {}
        for table, rows in data["rows"].items():
            text[table] = [
                {
                    name: re.sub(r"\\?(#?)\d+", r"\g<1>0", str(value))
                    if name in ("text", "description", "about", "file", "note", "lines") and value
                    else value is not None
                    if name in models
                    else value
                    for name, value in row.items()
                    if name != "pk"
                }
                for row in rows
            ]
        return text

    def test_links_lead_to_the_new_ones(self):
        self.fill()
        self.bring(self.take())
        new = Project.objects.get(key="NEW")
        a, b, c = (new.tasks.get(title=title) for title in ("Gutter", "Bug", "Kid"))
        document = Document.objects.get(project=new)
        self.assertEqual(c.parent, b)
        self.assertTrue(b.description.startswith(f"see #{a.pk}, [x](/t/{a.pk}), "), b.description)
        page = self.wim.get(f"/t/{b.pk}").content.decode()
        shown = re.search(r'data-testid="description-shown"(.*?)</div>', page, re.DOTALL)[1]
        self.assertEqual(
            re.findall(r'href="/t/(\d+)"', shown), [str(a.pk)] * 2
        )  # not the foreign #1
        self.assertEqual(Comment.objects.get(task=a).text, f"like #{c.pk}")
        self.assertEqual(Page.objects.get(project=new, title="Mortar").text, f"for #{b.pk}")
        self.assertEqual(Topic.objects.get(project=new).text, f"about #{a.pk}")
        self.assertEqual(Reply.objects.get(topic__project=new).text, f"in [it](/d/{document.pk})")
        self.assertEqual(list(document.tasks.all()), [a])
        answer = self.wim.get(f"/d/{document.pk}/versions/1")
        self.assertEqual(b"".join(answer), b"plan")
        answer = self.wim.get(f"/t/{a.pk}/files/{a.attachments.get().pk}")
        self.assertEqual(b"".join(answer), b"attached")

    def test_names_without_an_account(self):
        self.fill()
        content = self.take()
        self.elsewhere()
        self.assertContains(self.admin.get(self.bring(content).url), "rita")
        name = User.objects.get(name="rita")
        self.assertEqual((name.kind, name.is_active), ("name", False))
        new = Project.objects.get(key="NEW")
        self.assertEqual(new.tasks.get(title="Gutter").assignee, name)
        self.assertEqual(Entry.objects.get(task__project=new).user, name)
        for address in (
            "/p/NEW", "/p/NEW/members", "/p/NEW/tasks?status=all", "/hours", "/workload", "/p/NEW/reports",
            "/table?rows=assignee&across=status", f"/t/{new.tasks.get(title='Gutter').pk}", "/rates", "/dashboard",
            "/p/NEW/activity", "/timeline", "/people",
        ):  # fmt: skip
            self.assertEqual(self.admin.get(address).status_code, 200, address)
        self.assertContains(self.admin.get("/hours?from=2026-05-01&to=2026-05-31"), "rita")
        task = new.tasks.get(title="Gutter")
        self.assertEqual(self.save(self.admin, task, title="Pipe").status_code, 302)
        task.refresh_from_db()
        self.assertEqual((task.title, task.assignee), ("Pipe", name))
        # A second time it is the same name, and signing up with that address is possible.
        self.bring(content, key="NEW2")
        self.assertEqual(User.objects.filter(name="rita").count(), 1)
        self.sign_up("rita")

    def test_what_is_missing_is_made(self):
        self.fill()
        content = self.take()
        self.a.values.all().delete()
        Field.objects.all().delete()
        TaskType.objects.filter(name="Bug").update(name="Fault")
        self.bring(content)
        new = Project.objects.get(key="NEW")
        self.assertEqual(new.tasks.get(title="Bug").type.name, "Bug")
        self.assertEqual(new.tasks.get(title="Gutter").values.get().field.name, "Colour")
        self.assertEqual(Status.objects.filter(name="new").count(), 1)


class RefusedTest(TransferTest):
    def test_for_whom(self):
        self.assertEqual(self.rita.get("/p/HALL/take-out").status_code, 403)
        self.assertEqual(self.rita.get("/p/HALL/take-out/zip").status_code, 403)
        self.assertEqual(self.wim.get("/bring-in").status_code, 403)
        self.assertEqual(self.bring(self.take(), client=self.wim).status_code, 403)

    def test_key_that_is_taken(self):
        self.assertRefused(self.bring(self.take(), key="ROOF"), "ROOF", 422)

    def test_other_files(self):
        self.assertRefused(self.bring(b"PK nonsense"), "ZIP", 422)
        self.assertRefused(self.bring(self.packed({"a.txt": "x"})), "taken out", 422)

    def packed(self, files):
        content = io.BytesIO()
        with zipfile.ZipFile(content, "w") as archive:
            for name, text in files.items():
                archive.writestr(name, text)
        return content.getvalue()

    def test_damaged(self):
        """Whatever is changed in the file: it is refused, or brought in, and nothing half."""
        self.new_task(title="Gutter", due="2027-05-14")
        self.wim.post(f"/t/{Task.objects.get().pk}/comments", {"comment": "x"})
        archive = zipfile.ZipFile(io.BytesIO(self.take()))
        text = archive.read("data.json").decode()
        for value in (None, "x", -1, 10**30, [], {}, "\0"):
            for name in ("title", "due", "status", "type", "created_by", "version", "percent", "members", "rows",
                         "people", "types", "statuses", "key", "pk", "text", "user", "role"):  # fmt: skip
                data = json.loads(text)
                self.replace(data, name, value)
                before = Task.objects.count(), Project.objects.count()
                answer = self.bring(self.packed({"data.json": json.dumps(data)}))
                with self.subTest(name=name, value=value):
                    self.assertIn(answer.status_code, (302, 422))
                    if answer.status_code == 422:
                        self.assertEqual((Task.objects.count(), Project.objects.count()), before)
                    else:
                        self.assertEqual(self.admin.get("/p/NEW/tasks?status=all").status_code, 200)
                        Task.objects.filter(project__key="NEW").update(parent=None)
                        Project.objects.filter(key="NEW").update(key=f"N{Project.objects.count()}")

    def replace(self, data, name, value):
        for key, inside in data.items() if isinstance(data, dict) else enumerate(data):
            if key == name:
                data[key] = value
            elif isinstance(inside, (dict, list)):
                self.replace(inside, name, value)
