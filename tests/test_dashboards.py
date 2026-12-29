"""Dashboards. Run: ./test.sh tests.test_dashboards"""

import re
from datetime import timedelta

from django.utils import timezone

from dashboards.models import Kind
from projects.models import Project
from tasks.models import Milestone, SavedView

from .test_custom import CustomTest


class DashboardTest(CustomTest):
    def add(self, block, client=None, expected=302, **more):
        answer = (client or self.boss).post("/dashboard/blocks", {"block": block} | more)
        self.assertEqual(answer.status_code, expected, self.error(answer))
        return answer

    def boxes(self, client=None, address="/dashboard"):
        """[(kind, text)]"""
        answer = (client or self.boss).get(address)
        self.assertEqual(answer.status_code, 200)
        found = re.findall(
            r'data-testid="block-box" data-block="([^"]*)" data-number="(\d+)"[^>]*>(.*?)</section>',
            answer.content.decode(), re.DOTALL,
        )  # fmt: skip
        self.numbers = [number for _, number, _ in found]
        return [(kind, " ".join(re.sub("<[^>]+>", " ", text).split())) for kind, _, text in found]

    def kinds(self, client=None, address="/dashboard"):
        return [kind for kind, _ in self.boxes(client, address)]

    def share(self, client=None, key="HALL"):
        answer = (client or self.boss).post("/dashboard/share", {"share_with": key})
        self.assertEqual(answer.status_code, 302, self.error(answer))
        found = re.search(r"/dashboards/\d+", self.wim.get(f"/p/{key}/dashboards").content.decode())
        return found[0]


class BlockTest(DashboardTest):
    def test_order_and_removing(self):
        self.assertEqual(self.boxes(), [])
        for kind in ("my tasks", "hours", "activity"):
            self.add(kind)
        a, b, c = self.boxes() and self.numbers
        move = lambda block, before, client=self.boss: (
            client.post(f"/dashboard/blocks/{block}/move", {"before": before}).status_code
        )
        self.assertEqual(move(c, a), 204)
        self.assertEqual(self.boxes() and self.numbers, [c, a, b])
        self.assertEqual(move(c, b), 204)
        self.assertEqual(self.boxes() and self.numbers, [a, c, b])
        self.assertEqual(move(a, ""), 204)
        self.assertEqual(self.boxes() and self.numbers, [c, b, a])
        self.assertEqual((move(a, a), move(a, "x"), move(a, c, self.wim)), (404, 404, 404))
        self.assertEqual(self.wim.post(f"/dashboard/blocks/{a}/remove").status_code, 404)
        self.boss.post(f"/dashboard/blocks/{b}/remove")
        self.assertEqual(self.kinds(), ["activity", "my tasks"])
        self.assertEqual(self.boxes(self.wim), [])

    def test_everything_can_be_shown(self):
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        boss = self.user("boss").pk
        self.new_task(title="Gutter", due=yesterday, assignee=boss, estimate="2")
        self.new_task(title="Door", type="Defect", status="done")
        Milestone.objects.create(project=self.hall, name="Shell", day=yesterday)
        self.boss.post(
            "/p/HALL/tasks/views", {"view_name": "Mine", "query": "assignee=" + str(boss)}
        )
        entries = {"name": "One", "first": "2020-01-01", "last": "2020-01-02"}
        self.boss.post("/p/HALL/stretches", entries)
        self.boss.post("/p/HALL/stretches/1/start")
        for project in ("HALL", ""):
            for kind in Kind.values:
                if kind != "saved view" or project:
                    self.add(kind, block_project=project, block_view="mine")
        found = self.boxes()
        self.assertEqual(len(found), 21)
        texts = dict(reversed(found))
        self.assertIn("Gutter", texts["my tasks"])
        self.assertNotIn("Door", texts["late tasks"])
        self.assertIn("Gutter", texts["late tasks"])
        self.assertIn("Gutter", texts["saved view"])
        self.assertIn("new 1 done 1", texts["tasks by status"])
        self.assertIn("boss 1 1 nobody 0 1", texts["tasks by person"])
        self.assertIn("Defect 0 1", texts["tasks by type"])
        self.assertIn("Shell late", texts["milestones"])
        self.assertIn("One", texts["stretch"])
        self.assertIn("New task: 2 Door", texts["activity"])

    def test_what_makes_no_sense(self):
        self.refuse(self.add("weather", expected=422), "Block")
        self.refuse(self.add("saved view", expected=422), "Name of the view")
        self.refuse(self.add("saved view", expected=422, block_view="x"), "no view")
        self.refuse(self.add("my tasks", expected=422, block_project="ROOF"), "Project")
        self.refuse(self.add("budget", self.wim, 422, block_project="HALL"), "Only managers")
        self.refuse(self.add("budget", self.wim, 422), "Only managers")


class SharingTest(DashboardTest):
    def test_with_their_own_rights(self):
        self.join(self.roof, "boss", "manager")
        self.join(self.roof, "guest", "worker")
        self.new_task(title="Gutter", assignee=self.user("wim").pk)
        self.boss.post("/p/HALL/tasks/views", {"view_name": "Own", "query": ""})
        self.boss.post("/p/HALL/tasks/views", {"view_name": "All", "query": "", "shared": "on"})
        for kind, project, view in (
            ("my tasks", "", ""), ("budget", "HALL", ""), ("budget", "", ""),
            ("tasks by status", "ROOF", ""), ("saved view", "HALL", "Own"),
            ("saved view", "HALL", "All"),
        ):  # fmt: skip
            self.add(kind, block_project=project, block_view=view)
        self.assertEqual(self.boss.post("/dashboard/share", {"share_with": "NO"}).status_code, 422)
        address = self.share()
        self.assertEqual(len(self.boxes()), 6)
        self.assertEqual(
            self.kinds(self.wim, address), ["my tasks", "tasks by status", "saved view"]
        )
        self.assertIn("Gutter", self.boxes(self.wim, address)[0][1])
        self.assertNotIn("Gutter", self.boxes(self.guest, address)[0][1])
        self.assertEqual(self.kinds(self.sign_up("new"), address), ["my tasks", "saved view"])
        self.assertEqual(self.wim.post("/dashboard/share/HALL/remove").status_code, 404)
        self.boss.post("/dashboard/share/HALL/remove")
        self.assertEqual(self.wim.get(address).status_code, 404)

    def test_only_for_those_who_see_the_project(self):
        self.join(self.roof, "boss", "manager")
        self.add("activity")
        address = self.share(key="ROOF")
        self.assertEqual(self.wim.get(address).status_code, 200)
        self.assertEqual(self.guest.get(address).status_code, 404)
        self.assertEqual(
            self.guest.post("/dashboard/share", {"share_with": "HALL"}).status_code, 422
        )

    def test_when_something_disappears(self):
        self.boss.post("/p/HALL/tasks/views", {"view_name": "Mine", "query": ""})
        self.add("saved view", block_project="HALL", block_view="MINE")
        self.add("budget", block_project="HALL")
        address = self.share()
        SavedView.objects.all().delete()
        self.assertIn("doesn't exist any more", self.boxes()[0][1].replace("&#x27;", "'"))
        self.assertEqual(self.boxes(self.wim, address), [])
        self.join(self.hall, "boss", "worker")
        self.assertEqual(self.kinds(), ["saved view"])
        self.assertContains(self.boss.get("/dashboard"), 'data-testid="left-out"')
        Project.objects.filter(key="HALL").update(archived_at=timezone.now())
        self.assertEqual(self.kinds(), ["saved view"])
