"""What goes from finished projects after some years. Run: ./test.sh tests.test_keep"""

import re
from datetime import date, timedelta
from pathlib import Path

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from hours.models import Entry, Month, WorkKind
from inbox.daily import run
from projects.models import Project
from tasks.models import Attachment, Comment, Task

from .test_security import SecurityTest


class KeepTest(SecurityTest):
    def setUp(self):
        super().setUp()
        self.join(self.roof, "rita", "manager")
        self.task = self.new_task(
            "ROOF", title="Ask wim", assignee=self.user("wim").pk, status="done"
        )
        address = f"/t/{self.task.pk}"
        self.wim.post(f"{address}/comments", {"comment": "@rita: all done"})
        self.wim.post(f"{address}/files", {"file": SimpleUploadedFile("plan.txt", b"plan")})
        kind = WorkKind.objects.first().pk
        self.wim.post(f"{address}/hours", {"day": "2026-11-05", "time": "2", "work_kind": kind})
        now, first = timezone.now(), date(2026, 11, 1)
        Month.objects.create(user=self.user("wim"), first=first, handed_in_at=now, approved_at=now)
        self.wim.post("/p/ROOF/new-page", {"title": "About wim", "text": "[[About wim]] and rita"})
        self.assertRedirects(self.rita.post("/p/ROOF/archive"), "/p/ROOF")

    def save(self, years="0", client=None, **fields):
        return (client or self.admin).post("/keep", {"years": years, "except": ""} | fields)

    def rows(self):
        page = self.admin.get("/keep?show=1").content.decode()
        rows = re.findall(r'data-testid="goes-row">(.*?)</tr>', page, re.DOTALL)
        return [" ".join(re.sub("<[^>]+>", " ", row).split()) for row in rows]

    def remove(self, client=None):
        return (client or self.admin).post("/keep/remove-now", {"project": self.roof.pk})

    def test_what_is_shown(self):
        self.assertEqual(self.rows(), [])
        self.save("1")
        self.assertEqual(self.rows(), [])
        Project.objects.filter(key="ROOF").update(archived_at=timezone.now() - timedelta(days=366))
        self.assertRegex(self.rows()[0], r"^ROOF Roof \d{4}-\d\d-\d\d 1 1 2$")
        self.save("1", **{"except": "hall, roof"})
        self.assertContains(self.admin.get("/keep"), 'value="HALL, ROOF"')
        self.assertEqual(self.rows(), [])
        self.save("")
        self.assertEqual(self.rows(), [])

    def test_refused(self):
        self.assertRefused(self.save("-1"), "whole number from 0", 422)
        self.assertRefused(self.save("x"), "whole number from 0", 422)
        self.assertRefused(self.save(**{"except": "HALL, NOPE"}), "no project NOPE", 422)
        self.assertEqual(self.save(client=self.rita).status_code, 403)
        self.assertEqual(self.remove(self.rita).status_code, 403)

    def test_removing(self):
        other = self.new_task(title="Stays")
        self.wim.post(f"/t/{other.pk}/comments", {"comment": "wim was here"})
        self.remove()
        self.assertEqual(Comment.objects.count(), 2)  # without a rule nothing goes
        self.save()
        path = Path(settings.MEDIA_ROOT) / Attachment.objects.get().file.name
        self.assertTrue(path.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.remove(), "/keep")
        self.assertFalse(path.exists())
        self.assertEqual([one.text for one in Comment.objects.all()], ["wim was here"])
        self.assertFalse(Attachment.objects.exists())
        task = Task.objects.get(pk=self.task.pk)
        self.assertEqual(
            (task.title, task.assignee, task.created_by.name),
            ("Ask removed person", None, "removed person"),
        )
        self.assertEqual(Entry.objects.get().user, self.user("wim"))  # it is in the month of wim
        for address in (
            f"/t/{task.pk}",
            "/p/ROOF",
            "/p/ROOF/wiki",
            "/p/ROOF/members",
            "/p/ROOF/activity",
        ):
            page = self.admin.get(address).content.decode().partition("<main")[2]
            self.assertNotRegex(page, r"\b(wim|rita)\b", address)
        self.assertEqual(self.rows(), [])
        self.assertIn("removed person", self.admin.get(f"/t/{task.pk}").content.decode())

    def test_by_itself(self):
        today = timezone.localdate()
        run(today)
        self.save()
        run(today)
        page = self.admin.get("/inbox").content.decode()
        self.assertIn("will be removed on", page)
        self.assertEqual(Comment.objects.count(), 1)
        run(today + timedelta(days=30))  # not for a day that is still to come
        self.assertEqual(Comment.objects.count(), 1)
        from keep.cleaning import daily

        self.assertEqual(daily(today + timedelta(days=6)), 0)
        self.assertEqual(daily(today + timedelta(days=7)), 1)
        self.assertEqual(Comment.objects.count(), 0)
