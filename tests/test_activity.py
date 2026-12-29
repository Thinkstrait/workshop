"""What's going on, and notices for all. Run: ./test.sh"""

import re
from html import unescape

from custom.models import Field
from documents.models import Folder
from notices.models import Notice

from . import test_documents, test_structure


class ActivityTest(test_documents.DocumentTest, test_structure.StructureTest):
    def rows(self, client=None, address="/p/HALL/activity", **filters):
        page = (client or self.wim).get(address, filters).content.decode()
        found = re.findall(r'<article data-testid="activity-row">.*?</article>', page, re.DOTALL)
        return [" ".join(unescape(re.sub("<[^>]+>", " ", row)).split())[6:] for row in found]

    def meet(self):
        answer = self.wim.post("/p/HALL/meetings", {
            "title": "Site", "day": "2027-05-14", "begin": "9:00", "minutes": "60", "repeat": "none",
        })  # fmt: skip
        self.assertEqual(answer.status_code, 302)

    def write_page(self, client, title, project="/p/HALL"):
        self.assertEqual(
            client.post(f"{project}/new-page", {"title": title, "text": "x"}).status_code, 302
        )

    def test_all_kinds(self):
        task = self.new_task()
        test_structure.StructureTest.edit(self, task, self.mara, status="waiting", priority="high")
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "Hello"})
        self.upload()
        self.write_page(self.mara, "Plaster")
        self.meet()
        expected = {
            "meeting": ["wim meeting New meeting: Site, 2027-05-14"],
            "page": ["mara page New page: Plaster"],
            "document": ["wim document New document: Plan"],
            "comment": [f"wim comment Comment: {task.pk} Clean the gutter Hello"],
            "task": [
                f"mara task Changed: {task.pk} Clean the gutter Status: new → waiting Priority: normal → high",
                f"wim task New task: {task.pk} Clean the gutter",
            ],
        }
        self.assertEqual(self.rows(), [row for rows in expected.values() for row in rows])
        for kind, rows in expected.items():
            self.assertEqual(self.rows(filter_kind=kind), rows)
        mara = self.user("mara").pk
        self.assertEqual(self.rows(filter_person=mara), expected["page"] + expected["task"][:1])
        self.assertEqual(self.rows(filter_person=mara, filter_kind="page"), expected["page"])
        self.assertEqual(self.wim.get("/activity?filter_kind=x").status_code, 422)

    def test_only_what_somebody_may_see(self):
        self.new_task("ROOF", title="Hidden beam")
        self.write_page(self.wim, "For all", project="")
        limited = self.folder("Secret", limited=True)
        self.upload(folder=limited, client=self.mara, title="Wages")
        draft = self.upload(content=b"two", title="Draft")
        self.assertEqual(self.rows(self.guest), [])
        self.assertEqual(
            self.rows(self.guest, "/activity"), ["wim page New page: For all Wiki of the firm"]
        )
        self.sign_up("zoe")
        self.join(self.roof, "zoe", "worker")
        for client, count in ((self.guest, 0), (self.rita, 1)):  # nobody learns of the roof
            self.assertEqual(client.get("/activity").content.decode().count(">zoe<"), count)
        self.assertEqual(self.guest.get("/p/ROOF/activity").status_code, 404)
        self.assertEqual(self.rows(), ["wim document New document: Draft"])
        self.assertEqual(len(self.rows(self.mara)), 2)
        self.assertIn("Hidden beam", " ".join(self.rows(self.rita, "/activity")))
        self.release(draft)
        self.assertEqual(
            self.rows(self.guest),
            ["mara document Version 1 released: Draft", "wim document New document: Draft"],
        )
        self.assertEqual(len(self.rows()), 3)
        self.mara.post(f"/d/{draft.pk}/delete")
        self.assertEqual(self.rows(), [])
        self.assertEqual(Folder.objects.count(), 1)

    def test_fields_only_for_managers(self):
        own = Field.objects.create(name="Margin", managers_only=True)
        task = self.new_task()
        entries = {"title": task.title, "type": "Task", "priority": "normal", "status": "new",
                   "percent": "0", "version": "1", own.key: "20"}  # fmt: skip
        self.assertEqual(self.mara.post(f"/t/{task.pk}", entries).status_code, 302)
        self.assertIn("Margin: nothing → 20", self.rows(self.mara)[0])
        self.assertEqual(len(self.rows()), 1)

    def test_pages(self):
        task = self.new_task()
        for number in range(100):
            task.comments.create(author=self.user("wim"), text=f"Comment {number}")
        self.assertEqual(len(self.rows()), 100)
        self.assertEqual(self.rows(page="2"), [f"wim task New task: {task.pk} Clean the gutter"])


class NoticeTest(test_structure.StructureTest):
    def write(self, text="Closed on Friday", project=""):
        answer = self.admin.post("/notices", {"text": text, "to_project": project})
        self.assertRedirects(answer, "/notices")
        return Notice.objects.first()

    def shown(self, client, address="/projects"):
        return len(self.on_page(address, "seen", client))

    def test_for_everybody(self):
        notice = self.write()
        for address in ("/inbox", "/projects", "/p/HALL", "/week", "/nowhere"):
            self.assertEqual(self.shown(self.guest, address), 1)
        self.assertContains(self.guest.get("/inbox"), "Closed on Friday")
        address = f"/notices/{notice.pk}/seen"
        self.assertRedirects(self.guest.post(address, {"next": "/week"}), "/week")
        self.assertEqual(self.guest.post(address, headers={"X-In-Place": "1"}).status_code, 204)
        self.assertRedirects(
            self.wim.post(address, {"next": "https://example.com/"}), "/", target_status_code=302
        )
        self.assertEqual([self.shown(c) for c in (self.guest, self.wim, self.rita)], [0, 0, 1])
        rows = self.on_page("/notices", "seen-row", self.admin)
        self.assertEqual(len(rows), 4)
        self.assertEqual(
            sorted(row.split(":")[0] for row in rows if "seen" in row), ["guest", "wim"]
        )

    def test_for_a_project(self):
        notice = self.write(project="ROOF")
        self.assertEqual([self.shown(c) for c in (self.wim, self.guest, self.admin)], [1, 0, 0])
        self.assertEqual(self.guest.post(f"/notices/{notice.pk}/seen").status_code, 302)
        self.assertEqual(notice.seen.count(), 0)
        self.assertEqual(len(self.on_page("/notices", "seen-row", self.admin)), 2)
        self.admin.post(f"/notices/{notice.pk}/remove")
        self.assertEqual(self.shown(self.wim), 0)

    def test_only_the_administrator(self):
        self.assertEqual(self.wim.get("/notices").status_code, 403)
        self.assertEqual(self.wim.post("/notices", {"text": "x"}).status_code, 403)
        self.assertEqual(self.wim.post(f"/notices/{self.write().pk}/remove").status_code, 403)
        self.refuse(self.admin.post("/notices", {"text": " "}), "Write something")
