"""Milestones, the roadmap, the page for the client, the calendar and its file. Run: ./test.sh

May 2027: the 1st is a Saturday, so the Mondays are the 3rd, 10th, 17th, 24th and 31st."""

import re
from datetime import timedelta
from html import unescape

from django.test import Client
from django.utils import timezone

from custom.models import Fixed, Status, TaskType
from projects.models import Holiday, Project
from tasks.milestone_views import _plain
from tasks.models import Milestone, Task

from .test_rules import TASK
from .test_structure import StructureTest, day


class MilestoneTest(StructureTest):
    def setUp(self):
        super().setUp()
        self.mara = self.sign_up("mara")
        for project in (self.hall, self.roof):
            self.join(project, "mara", "manager")

    def milestone(self, name="Shell", on=14, project="HALL", **fields):
        entries = {"name": name, "day": day(on) if isinstance(on, int) else on, **fields}
        answer = self.mara.post(f"/p/{project}/milestones", entries)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Milestone.objects.get(pk=answer.url.removeprefix("/m/"))

    def save_milestone(self, milestone, client=None, **fields):
        m = Milestone.objects.get(pk=milestone.pk)
        entries = {
            "name": m.name,
            "day": m.day,
            "description": m.description,
            "amount": "" if m.amount is None else m.amount,
            "version": m.version,
        } | ({"for_inside": "on"} if m.for_inside else {})
        return (client or self.mara).post(f"/m/{m.pk}", entries | fields)

    def saved(self, *args, **fields):
        answer = self.save_milestone(*args, **fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def to_day(self, milestone, number, **fields):
        self.saved(milestone, day=day(number), **{"reason": "Rain"} | fields)

    def close(self, milestone, target="", client=None):
        entries = {"move_open_to": getattr(target, "pk", target)}
        return (client or self.mara).post(f"/m/{milestone.pk}/close", entries)

    def closed(self, *args):
        answer = self.close(*args)
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def rows(self, client=None, project="HALL", query=""):
        """{name of the milestone: {data-testid: [texts]}}"""
        page = (client or self.mara).get(f"/p/{project}/roadmap{query}").content.decode()
        page = re.sub("<template.*?</template>", "", page, flags=re.DOTALL)
        found = {}
        for row in re.findall(r'<tr data-testid="milestone-row".*?</tr>', page, re.DOTALL):
            cells = {}
            pattern = r'<(\w+)[^>]*data-testid="([\w-]+)"[^>]*>(.*?)</\1>'
            for _, name, text in re.findall(pattern, row[4:], re.DOTALL):
                text = " ".join(unescape(re.sub("<[^>]+>", " ", text)).split())
                cells.setdefault(name, []).append(text)
            found[cells["open"][0]] = cells
        return found


class RulesTest(MilestoneTest):
    def test_only_managers_change_milestones(self):
        shell = self.milestone(amount="100", for_inside="on")
        for client in (self.wim, self.rita, self.guest):
            self.refuse(client.get("/p/HALL/milestones"), "manager", status=403)
            for address in (
                "/p/HALL/milestones",
                f"/m/{shell.pk}",
                f"/m/{shell.pk}/close",
                f"/m/{shell.pk}/open",
            ):
                self.refuse(
                    client.post(address, {"name": "x", "day": day(1)}), "manager", status=403
                )
        self.assertEqual(Milestone.objects.get().name, "Shell")
        self.assertEqual(self.guest.get(f"/m/{shell.pk}").status_code, 200)
        Project.objects.update(public=False)
        for address in (
            f"/m/{shell.pk}",
            f"/m/{shell.pk}/done",
            f"/m/{shell.pk}/done.md",
            "/p/HALL/roadmap",
            "/p/HALL/calendar",
        ):
            self.assertEqual(self.guest.get(address).status_code, 404, address)

    def test_what_has_to_be_filled_in(self):
        self.milestone()
        for fields, reason in (
            ({"name": ""}, "needs a name"),
            ({"name": "shell"}, "already a milestone"),
            ({"day": ""}, "needs a day"),
            ({"day": "14.5.2027"}, "2027-05-14"),
            ({"amount": "-1"}, "less than 0"),
            ({"amount": "many"}, "number of euros"),
        ):
            answer = self.mara.post("/p/HALL/milestones", {"name": "Roof", "day": day(1)} | fields)
            self.refuse(answer, reason)
        comma = self.milestone("Comma", amount="99,50")
        self.assertEqual(comma.amount_text, "99.50 €")
        self.assertEqual(self.milestone("Whole", amount="1200").amount_text, "1200 €")

    def test_nobody_saves_over_a_newer_state(self):
        shell = self.milestone()
        self.saved(shell, name="New")
        self.refuse(
            self.save_milestone(shell, name="Old", version=1), "has been changed", status=409
        )
        self.assertEqual(Milestone.objects.get().name, "New")

    def test_entered_days_are_refused(self):
        shell, later = self.milestone(), self.milestone("Later", 20)
        self.new_task(milestone=shell.pk, due=day(14))
        for fields in ({"due": day(15)}, {"start": day(15)}, {"start": day(10), "days": "6"}):
            answer = self.wim.post("/p/HALL/new-task", TASK | {"milestone": shell.pk} | fields)
            self.refuse(answer, "can't be after 2027-05-14")
        task = self.new_task(milestone="Later", due=day(20))  # by its name
        self.assertEqual(task.milestone, later)
        self.refuse(self.edit(task, due=day(21)), "can't be after 2027-05-20")
        self.refuse(self.edit(task, milestone=shell.pk), "can't be after 2027-05-14")
        self.change(task, milestone=shell.pk, due=day(13))
        # Also where only a day is sent: in the list, on the timeline, in the calendar.
        answer = self.wim.post(f"/t/{task.pk}/quick", {"due": day(15)})
        self.assertIn("can't be after", answer.content.decode())
        for address in ("timeline", "calendar"):
            answer = self.wim.post(f"/p/HALL/{address}/move", {"number": task.pk, "by": 2})
            self.refuse(answer, "can't be after")
        self.assertEqual(self.days(task), (None, 13))
        self.change(task, milestone="", due=day(30))

    def test_parents_have_the_days_of_their_subtasks(self):
        shell = self.milestone()
        top = self.new_task(milestone=shell.pk)
        sub = self.new_task(parent=top.pk, start=day(3), due=day(14))
        self.refuse(self.edit(sub, due=day(15)), "can't be after 2027-05-14", "above it")
        other = self.new_task(due=day(20))
        self.refuse(self.edit(other, parent=top.pk), "can't be after 2027-05-14")
        # Not by a detour either: it would be there again when it is opened.
        self.refuse(self.edit(other, status="cancelled", parent=top.pk), "can't be after")
        self.refuse(self.edit(sub, status="cancelled", due=day(20)), "can't be after")
        answer = self.wim.post("/p/HALL/timeline/move", {"number": top.pk, "by": 1})
        self.refuse(answer, "would end after 2027-05-14")
        self.assertEqual(self.days(sub), (3, 14))
        top = self.new_task()
        self.new_task(parent=top.pk, due=day(20))
        self.refuse(self.edit(top, milestone=shell.pk), "can't be after")

    def test_what_follows_can_get_too_late(self):
        shell = self.milestone()
        first = self.new_task(start=day(3), due=day(5))
        second = self.new_task(title="Second", milestone=shell.pk, start=day(6), due=day(12))
        self.new_task(milestone=shell.pk, due=day(1))
        self.linked(second, "follows", first)
        self.assertNotIn("danger", self.rows()["Shell"])
        self.change(first, due=day(9))
        self.assertEqual(self.days(second), (10, 16))
        row = self.rows()["Shell"]
        self.assertEqual((row["danger"], len(row["late-task"])), (["in danger"], 1))
        self.assertIn("Second", row["late-task"][0])
        self.assertIn("in danger", self.on_page(f"/m/{shell.pk}", "danger"))
        self.change(second, title="It can still be changed", estimate="3")
        self.refuse(self.edit(second, due=day(15)), "can't be after")
        self.change(second, status="done")
        self.assertNotIn("danger", self.rows()["Shell"])

    def test_which_ones_can_be_chosen(self):
        self.milestone("Private")
        shared = self.milestone("Shared", for_inside="on")
        own = self.milestone("Own", project="ROOF")

        def choices(address):
            page = self.wim.get(address).content.decode()
            select = re.search(r'<select name="milestone".*?</select>', page, re.DOTALL)[0]
            return re.findall(r"<option[^>]*>([^<]*)<", select)[1:]

        self.assertEqual(choices("/p/HALL/new-task"), ["Private", "Shared"])
        self.assertEqual(choices("/p/ROOF/new-task"), ["Shared", "Own"])
        self.refuse(
            self.wim.post("/p/ROOF/new-task", TASK | {"milestone": "Private"}), "choose one"
        )
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"milestone": own.pk}), "choose one")
        task = self.new_task("ROOF", milestone=shared.pk)
        self.saved(shared, for_inside="")
        self.assertEqual(Milestone.objects.get(pk=shared.pk).for_inside, False)
        self.change(task, title="It stays")
        self.assertEqual(Task.objects.get(pk=task.pk).milestone, shared)
        self.closed(own)
        self.assertEqual(choices("/p/ROOF/new-task"), [])

    def test_a_page_that_does_not_know_milestones_changes_nothing(self):
        task = self.new_task(milestone=self.milestone().pk, client_text="Done well")
        self.save(self.wim, task, title="New")
        task.refresh_from_db()
        self.assertEqual(
            (task.title, task.milestone.name, task.client_text), ("New", "Shell", "Done well")
        )
        self.change(task, client_text="", milestone="")
        changes = {(c.field, c.old, c.new) for c in task.changes.all()}
        self.assertIn(("milestone", "Shell", ""), changes)
        self.assertIn(("client_text", "Done well", ""), changes)
        copy = self.wim.post(f"/t/{task.pk}/copy")
        self.assertEqual(copy.status_code, 302)


class ClosingTest(MilestoneTest):
    def test_open_tasks(self):
        shell, target = self.milestone(for_inside="on"), self.milestone("Roof", 13)
        done = self.new_task(milestone=shell.pk)
        self.change(done, status="done")
        left = self.new_task("ROOF", title="Left", milestone=shell.pk, due=day(14))
        self.refuse(self.close(shell), "Still open", "Left")
        self.refuse(self.close(shell, target), "can't be used", "Left")
        self.saved(target, for_inside="on")
        self.refuse(self.close(shell, target), "ends after 2027-05-13", "Left")
        self.refuse(self.close(shell, shell), "choose one")
        self.to_day(target, 14)
        self.closed(shell, target)
        self.assertEqual(Task.objects.get(pk=left.pk).milestone, target)
        self.assertEqual(Task.objects.get(pk=done.pk).milestone, shell)
        self.assertEqual(left.changes.get().user, self.user("mara"))
        self.refuse(self.close(shell), "closed already")

    def test_nothing_comes_in_or_goes_out(self):
        shell = self.milestone()
        top = self.new_task(milestone=shell.pk)
        sub = self.new_task(parent=top.pk, milestone=shell.pk)
        free = self.new_task(parent=top.pk)
        for task in (sub, free, top):
            self.change(task, status="done")
        other = self.new_task()
        self.closed(shell)
        self.refuse(self.edit(other, milestone=shell.pk), "no tasks can be added")
        self.refuse(
            self.wim.post("/p/HALL/new-task", TASK | {"milestone": shell.pk}),
            "no tasks can be added",
        )
        self.refuse(self.edit(sub, milestone=""), "can't leave it")
        self.refuse(self.mara.post(f"/t/{sub.pk}/delete"), "can't leave it")
        self.refuse(self.edit(sub, status="new"), "can't be opened")
        self.refuse(self.edit(free, status="new"), "can't be opened")  # it would open the parent
        self.change(sub, title="Texts can still be corrected", client_text="Nice")
        self.assertEqual(self.mara.post(f"/m/{shell.pk}/open").status_code, 302)
        self.change(sub, status="new")
        self.change(sub, milestone="")
        self.change(other, milestone=shell.pk)

    def test_a_status_of_its_tasks_stays_closed(self):
        self.admin.post("/statuses", {"name": "Checked", "closed": "on"})
        address = f"/statuses/{Status.objects.get(name='Checked').pk}"
        shell = self.milestone()
        self.change(self.new_task(milestone=shell.pk), status="Checked")
        self.closed(shell)
        self.refuse(self.admin.post(address, {"name": "Checked"}), "closed milestones")
        self.assertEqual(
            self.admin.post(address, {"name": "Seen", "closed": "on"}).status_code, 302
        )
        self.mara.post(f"/m/{shell.pk}/open")
        self.assertEqual(self.admin.post(address, {"name": "Seen"}).status_code, 302)


class DayTest(MilestoneTest):
    def setUp(self):
        super().setUp()
        Project.objects.update(works_on="12345")

    def test_dragging_a_parent_over_new_holidays(self):
        top = self.new_task(milestone=self.milestone(on=7).pk)
        sub = self.new_task(parent=top.pk, start=day(3), due=day(7))
        for number in (5, 6):
            Holiday.objects.create(day=day(number), name="Free")
        answer = self.wim.post("/p/HALL/calendar/move", {"number": top.pk, "by": -3})
        self.refuse(answer, "would end after 2027-05-07")
        self.assertEqual(self.days(sub), (3, 7))

    def test_history(self):
        shell = self.milestone()
        self.refuse(self.save_milestone(shell, day=day(20)), "give the reason")
        self.to_day(shell, 20)
        self.to_day(shell, 19, reason="")
        self.saved(shell, name="Other")
        rows = self.on_page(f"/m/{shell.pk}", "change-row")
        self.assertEqual(len(rows), 2)
        for part in ("mara", "2027-05-14", "2027-05-20", "Rain"):
            self.assertIn(part, rows[1])

    def test_open_tasks_move_only_when_asked(self):
        shell = self.milestone(on=14)
        task = self.new_task(milestone=shell.pk, start=day(10), due=day(12))
        done = self.new_task(milestone=shell.pk, start=day(3), due=day(4))
        self.change(done, status="done")
        end = self.new_task(milestone=shell.pk, due=day(14))
        elsewhere = self.new_task(start=day(10), due=day(12))
        self.to_day(shell, 17)
        self.assertEqual(self.days(task), (10, 12))
        self.to_day(shell, 24, move_tasks="on")
        self.assertEqual(
            [self.days(t) for t in (task, done, end, elsewhere)],
            [(17, 19), (3, 4), (None, 21), (10, 12)],
        )
        self.to_day(shell, 10, move_tasks="on")
        self.assertEqual([self.days(t) for t in (task, done, end)], [(3, 5), (3, 4), (None, 7)])

    def test_free_days_make_nobody_late(self):
        shell = self.milestone(on=14)
        whole = self.new_task(milestone=shell.pk, start=day(10), due=day(14))
        short = self.new_task(milestone=shell.pk, start=day(11), due=day(12))
        self.to_day(shell, 15, move_tasks="on")
        self.assertEqual((self.days(whole), self.days(short)), ((10, 14), (12, 13)))
        self.to_day(shell, 13, move_tasks="on")
        self.assertEqual((self.days(whole), self.days(short)), ((7, 13), (10, 11)))
        self.assertNotIn("danger", self.rows()["Shell"])

    def test_dependencies_hold(self):
        shell = self.milestone(on=21)
        before = self.new_task(start=day(3), due=day(7))
        a = self.new_task(milestone=shell.pk, start=day(17), due=day(18))
        b = self.new_task(milestone=shell.pk, start=day(19), due=day(21))
        behind = self.new_task(start=day(24), due=day(24))
        for second, first in ((a, before), (b, a), (behind, b)):
            self.linked(second, "follows", first)
        self.to_day(shell, 28, move_tasks="on")
        self.assertEqual([self.days(t) for t in (a, b, behind)], [(24, 25), (26, 28), (31, 31)])
        # Three weeks earlier: a has to wait for the one before it, and b for a.
        self.to_day(shell, 7, move_tasks="on")
        self.assertEqual([self.days(t) for t in (before, a, b)], [(3, 7), (10, 11), (12, 14)])
        self.assertEqual(len(self.rows()["Shell"]["late-task"]), 2)
        self.assertEqual(a.changes.filter(field="start").count(), 2)  # not one for a detour

    def test_parents_move_with_what_is_in_them(self):
        shell, other = self.milestone(on=14), self.milestone("Other", on=14)
        top = self.new_task(milestone=shell.pk)
        sub = self.new_task(parent=top.pk, milestone=shell.pk, start=day(3), due=day(4))
        free = self.new_task(parent=top.pk, start=day(5), due=day(6))
        foreign = self.new_task(parent=top.pk, milestone=other.pk, start=day(7), due=day(7))
        self.to_day(shell, 21, move_tasks="on")
        self.assertEqual(
            [self.days(t) for t in (sub, free, foreign, top)], [(10, 11), (12, 13), (7, 7), (7, 13)]
        )

    def test_fixed_days(self):
        shell = self.milestone()
        self.new_task(title="Ordered", milestone=shell.pk, due=day(10))
        Fixed.objects.create(type=TaskType.objects.first(), status_id=Status.NEW, builtin="due")
        answer = self.save_milestone(shell, day=day(21), reason="Rain", move_tasks="on")
        self.refuse(answer, "fixed in its present status", "Ordered")
        shell.refresh_from_db()
        self.assertEqual(str(shell.day), day(14))


class RoadmapTest(MilestoneTest):
    def test_order_counts_and_progress(self):
        today = timezone.localdate()
        self.milestone("Third", today + timedelta(days=3))
        first = self.milestone("First", today - timedelta(days=1), description="Walls")
        self.milestone("Second", today)
        top = self.new_task(milestone=first.pk, estimate="50")
        self.new_task(milestone=first.pk, parent=top.pk, estimate="3", percent="100")
        self.new_task(milestone=first.pk, estimate="1", percent="0")
        gone = self.new_task(milestone=first.pk, estimate="100")
        self.change(gone, status="cancelled")
        rows = self.rows()
        self.assertEqual(list(rows), ["First", "Second", "Third"])
        self.assertEqual([name for name, row in rows.items() if "late" in row], ["First"])
        row = rows["First"]
        self.assertEqual(
            (row["open-count"], row["closed-count"], row["percent"]), (["3"], ["1"], ["75 %"])
        )
        self.assertEqual(row["description"], ["Walls"])

    def test_closed_ones_are_hidden(self):
        shell = self.milestone()
        self.milestone("Roof")
        self.closed(shell)
        self.assertEqual(list(self.rows()), ["Roof"])
        self.assertEqual(list(self.rows(query="?closed=1")), ["Shell", "Roof"])
        self.assertNotIn("late", self.rows(query="?closed=1")["Shell"])

    def test_amounts_are_only_for_managers(self):
        shell = self.milestone(amount="4711", for_inside="on")
        self.milestone("Roof", amount="815.50")
        self.milestone("Nothing")
        self.closed(shell)
        rows = self.rows(query="?closed=1")
        self.assertEqual(
            [row.get("amount") for row in rows.values()], [["4711 €"], ["815.50 €"], None]
        )
        self.assertEqual(self.on_page("/p/HALL/roadmap", "amount-reached", self.mara), ["4711 €"])
        self.assertEqual(
            self.on_page("/p/HALL/roadmap", "amount-to-come", self.admin), ["815.50 €"]
        )
        self.new_task(assignee=self.user("wim").pk)
        self.wim.get("/calendar-address")
        secret = self.user("wim").calendar_secret
        for client in (self.wim, self.rita, self.guest):
            for address in (
                "/p/HALL/roadmap?closed=1", f"/m/{shell.pk}", f"/m/{shell.pk}/done", "/calendar",
                f"/m/{shell.pk}/done.md", "/p/HALL/calendar?month=2027-05", f"/calendar/{secret}.ics",
            ):  # fmt: skip
                page = client.get(address).content.decode()
                # Neither the present time nor a random secret counts, which can be like an amount.
                page = re.sub(r"\bDTSTAMP:\w+|\b[A-Za-z0-9]{64}\b", "", page)
                for word in ("4711", "815", "€", "amount"):
                    self.assertNotIn(word, page, address)

    def test_hidden_projects(self):
        shell = self.milestone(for_inside="on", on=5)
        first = self.new_task("ROOF", due=day(1))
        secret = self.new_task(
            "ROOF", title="Secret beam", milestone=shell.pk, start=day(2), due=day(5)
        )
        self.linked(secret, "follows", first)
        self.change(first, due=day(3))
        row = self.rows(self.guest)["Shell"]
        self.assertEqual(
            (row["open-count"], row["late-task"]),
            (["1"], ["a task in a project that you can't see"]),
        )
        for address in (
            "/p/HALL/roadmap",
            f"/m/{shell.pk}",
            f"/m/{shell.pk}/done",
            "/p/HALL/calendar?month=2027-05",
        ):
            self.assertNotContains(self.guest.get(address), "Secret beam")
        # The other way round: somebody who only sees the project inside.
        Project.objects.filter(key="HALL").update(public=False)
        self.join(self.roof, "guest", "worker")
        self.assertEqual(self.guest.get("/p/HALL").status_code, 404)
        for address in (
            f"/m/{shell.pk}",
            f"/m/{shell.pk}/done",
            f"/m/{shell.pk}/done.md",
            "/p/ROOF/roadmap",
            f"/t/{secret.pk}",
        ):
            page = self.guest.get(address)
            self.assertContains(page, "Shell")
            self.assertNotContains(page, "HALL")
            self.assertNotContains(page, "Town hall")


class ClientTest(MilestoneTest):
    def test_what_the_client_reads(self):
        shell = self.milestone(description="They pay late")
        me = self.user("wim").pk
        for title, kind, status, text in (
            ("Gutter leaks", "Defect", "done", "Gutter <repaired>\nand *cleaned*"),
            ("Walls", "Task", "done", ""),
            ("Still open", "Task", "in progress", "Not yet"),
            ("Dropped", "Task", "cancelled", "Never"),
        ):
            task = self.new_task(title=title, type=kind, milestone=shell.pk, client_text=text, assignee=me, estimate="77", description="Inner thoughts")  # fmt: skip
            self.change(task, status=status)
        page = f"/m/{shell.pk}/done"
        self.assertEqual(
            self.on_page(page, "type-group"),
            ["Task Walls", "Defect Gutter <repaired> and *cleaned*"],
        )
        text = self.wim.get(f"{page}.md")
        self.assertIn('attachment; filename="shell.md"', text["Content-Disposition"])
        self.assertEqual(
            text.content.decode(),
            "# Shell\n\nTown hall, 2027-05-14\n\n## What we've done\n\n### Task\n\n- Walls\n\n"
            "### Defect\n\n- Gutter \\<repaired\\>  \n  and \\*cleaned\\*\n",
        )
        for address in (page, f"{page}.md"):
            shown = self.wim.get(address).content.decode()
            for inner in (
                "Gutter leaks",
                "Still open",
                "Not yet",
                "Dropped",
                "Never",
                "wim",
                "77",
                "Inner",
                "pay late",
            ):
                self.assertNotIn(inner, shown)

    def test_signs_of_markdown(self):
        for text, expected in (
            ("# 1", "\\# 1"),
            ("- a", "\\- a"),
            ("1. a", "1\\. a"),
            ("North (2.5 m), no. 3", "North (2.5 m), no. 3"),
            ("a_b", "a\\_b"),
            ("A & B &amp;", "A & B \\&amp;"),
            ("a\n\n\nb", "a\n\n  b"),
        ):
            self.assertEqual(_plain(text, "  ").replace("\n  \n", "\n\n"), expected)


class CalendarTest(MilestoneTest):
    def entries(self, address, client=None):
        """{day: [titles]}"""
        page = (client or self.wim).get(address).content.decode()
        found = {}
        for part in re.split(r'(?=<div class="day-box)', page):
            if name := re.search(r'data-testid="day" data-day="([\d-]+)"', part):
                texts = re.findall(r'data-testid="entry"[^>]*>(.*?)</a>', part, re.DOTALL)
                found[name[1]] = [unescape(re.sub("<[^>]+>", "", text)).strip() for text in texts]
        return found

    def filled(self, *args):
        return {name: texts for name, texts in self.entries(*args).items() if texts}

    def move(self, address, task, by, client=None):
        return (client or self.wim).post(address, {"number": task.pk, "by": by, "version": 1})

    def test_a_month(self):
        self.milestone(for_inside="on")
        me = self.user("wim").pk
        self.new_task(title="Long", start="2027-04-20", due=day(3), assignee=me)
        self.new_task(title="Short", start=day(31), due=day(31))
        self.new_task(title="Around", start="2027-04-01", due="2027-06-30")
        self.new_task("ROOF", title="Inside", start=day(5), due="2027-06-05", assignee=me)
        found = self.entries("/p/HALL/calendar?month=2027-05")
        self.assertEqual((len(found), min(found), max(found)), (31, day(1), day(31)))
        self.assertEqual(
            self.filled("/p/HALL/calendar?month=2027-05"),
            {day(3): ["Long ◂"], day(14): ["◆ Shell"], day(31): ["Short"]},
        )
        self.assertEqual(
            self.filled("/calendar?month=2027-05"),
            {day(3): ["Long ◂"], day(5): ["▸ Inside"], day(14): ["◆ Shell"]},
        )
        self.assertEqual(self.filled("/calendar?month=2027-05", self.guest), {})
        for text in ("2027-13", "x", "0000-01", ""):
            now = timezone.localdate().isoformat()
            self.assertIn(now, self.entries(f"/calendar?month={text}"))
        page = self.wim.get("/calendar?month=2027-12").content.decode()
        self.assertIn("month=2028-01", page)
        self.assertIn("month=2027-11", page)
        self.assertEqual(self.wim.get("/calendar?month=9999-12").status_code, 200)
        self.assertEqual(self.wim.get("/calendar?month=0001-01").status_code, 200)

    def test_dragging(self):
        Project.objects.update(works_on="12345")
        task = self.new_task(start=day(6), due=day(10))  # three working days
        answer = self.move("/p/HALL/calendar/move?month=2027-05", task, 7)
        self.assertRedirects(answer, "/p/HALL/calendar?month=2027-05")
        self.assertEqual(self.days(task), (13, 17))
        self.move("/calendar/move", task, 2)
        self.assertEqual(self.days(task), (17, 19))
        top = self.new_task()
        sub = self.new_task(parent=top.pk, start=day(3), due=day(4))
        self.move("/calendar/move", top, 1)
        self.assertEqual(self.days(sub), (4, 5))
        for by in ("x", "", "9999999"):
            self.refuse(self.move("/calendar/move", task, by), "number of days")
        self.assertEqual(self.move("/calendar/move", task, 1, self.rita).status_code, 403)
        self.assertEqual(self.move("/p/ROOF/calendar/move", task, 1).status_code, 404)
        self.assertEqual(self.days(task), (17, 19))

    def file(self, address):
        answer = Client().get(address)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer["Content-Type"], "text/calendar; charset=utf-8")
        text = answer.content.decode()
        self.assertTrue(all(len(line.encode()) <= 75 for line in text.split("\r\n")))
        return text.replace("\r\n ", "").split("\r\n")

    def address(self, client):
        return self.on_page("/calendar-address", "address", client)[0].removeprefix(
            "http://testserver"
        )

    def test_for_the_phone(self):
        me = self.user("wim").pk
        self.milestone()
        self.milestone("Beams", project="ROOF")
        long = "Zürich, " + "ä" * 90
        self.new_task(title=long, start=day(3), due=day(5), assignee=me)
        self.new_task(title="No days", assignee=me)
        self.new_task(title="Not mine", due=day(5))
        gone = self.new_task(title="Gone", due=day(5), assignee=me)
        self.change(gone, status="cancelled")
        address = self.address(self.wim)
        lines = self.file(address)
        titles = [line for line in lines if line.startswith("SUMMARY")]
        self.assertEqual(
            titles,
            [
                "SUMMARY:" + long.replace(",", "\\,"),
                "SUMMARY:Milestone: Shell",
                "SUMMARY:Milestone: Beams",
            ],
        )
        start = lines.index("DTSTART;VALUE=DATE:20270503")
        self.assertEqual(lines[start + 1], "DTEND;VALUE=DATE:20270506")

        self.roof.memberships.filter(user=me).delete()
        self.assertNotIn("SUMMARY:Milestone: Beams", self.file(address))
        self.assertNotEqual(self.address(self.rita), address)
        self.wim.post("/calendar-address")
        self.assertEqual(Client().get(address).status_code, 404)
        address = self.address(self.wim)
        self.file(address)
        self.admin.post(f"/people/{me}/locked", {"locked": "1"})
        self.assertEqual(Client().get(address).status_code, 404)

    def test_free_days_are_marked(self):
        Holiday.objects.create(day=day(6), name="Ascension")
        self.assertContains(self.wim.get("/calendar?month=2027-05"), "Ascension")
