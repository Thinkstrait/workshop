"""Statuses, the steps between them, fixed fields, how long tasks lie around. Run: ./test.sh"""

import re
from datetime import timedelta
from html import unescape

from custom.models import Fixed, Status, Step
from tasks.models import Change, Relation, Stay, Task

from .test_custom import CustomTest
from .test_rules import TASK
from .test_structure import day


class StepsTest(CustomTest):
    def setUp(self):
        super().setUp()
        for name, closed in (("ordered", ""), ("to be checked", ""), ("delivered", "on")):
            self.status(name, closed)

    def status(self, name, closed=""):
        entries = {"name": name} | ({"closed": closed} if closed else {})
        self.assertRedirects(self.admin.post("/statuses", entries), "/statuses")

    def step(self, old, new, role="worker", kind="Task", **more):
        entries = {"type": kind, "old": old, "new": new, "role": role} | more
        answer = self.admin.post("/steps", entries)
        self.assertRedirects(answer, "/steps", msg_prefix=self.error(answer) or "")

    def fix(self, status, field, kind="Task"):
        entries = {"fixed_type": kind, "fixed_status": status, "fixed_field": field}
        self.assertRedirects(self.admin.post("/steps/fixed", entries), "/steps")

    def after_subtasks(self, status, kind="Task"):
        entries = {"parent_type": kind, "parent_status": status}
        self.assertRedirects(self.admin.post("/steps/parent", entries), "/steps")

    def is_now(self, task, status):
        self.assertEqual(Task.objects.get(pk=task.pk).status.name, status)

    def offered(self, task, client=None):
        page = (client or self.wim).get(f"/t/{task.pk}").content.decode()
        select = re.search(r'<select name="status".*?</select>', page, re.DOTALL)[0]
        return re.findall(r'<option value="([^"]*)"', select)

    def notes(self, answer, client=None):
        page = (client or self.wim).get(answer.url).content.decode()
        return " ".join(unescape(n) for n in re.findall(r'class="notice"[^>]*>(.*?)</p>', page))


class StatusTest(StepsTest):
    def test_administrator_only(self):
        self.step("new", "done")
        self.fix("done", "title")
        step, fixed = Step.objects.get(), Fixed.objects.get()
        for address in (
            "/statuses", "/statuses/6", "/statuses/6/up", "/steps", "/steps/fixed", "/steps/parent",
            f"/steps/{step.pk}/remove", f"/steps/fixed/{fixed.pk}/remove",
        ):  # fmt: skip
            self.assertRefused(self.boss.post(address, {"name": "x"}), "administrator", 403)
        for address in ("/statuses", "/statuses/6", "/steps"):
            self.assertRefused(self.boss.get(address), "administrator", 403)

    def test_names_and_order(self):
        self.refuse(self.admin.post("/statuses", {"name": "ORDERED"}), "already")
        self.refuse(self.admin.post("/statuses", {"name": "New"}), "already")
        self.refuse(self.admin.post("/statuses", {"name": "Open"}), "filter")
        self.refuse(self.admin.post("/statuses", {"name": ""}), "name")
        self.assertEqual(self.admin.get("/statuses/4").status_code, 404)  # stay as they are
        ordered = Status.objects.get(name="ordered")
        for _ in range(3):
            self.admin.post(f"/statuses/{ordered.pk}/up")
        order = "new,in progress,ordered,waiting,done,cancelled,to be checked,delivered".split(",")
        self.assertEqual(self.offered(self.new_task()), order)
        task = self.new_task()
        self.change(task, status="ordered")
        self.admin.post(f"/statuses/{ordered.pk}", {"name": "on order"})
        self.assertIn("on order", self.on_page("/p/HALL/tasks", "status"))
        self.change(task, status="ordered", title="x")  # the page was open meanwhile

    def test_open_goes_by_the_status(self):
        top = self.new_task(title="Top", assignee=self.user("wim").pk, due="2020-01-01")
        sub = self.new_task(title="Sub", parent=top.pk)
        blocker = self.new_task(title="Blocker")
        self.linked(blocker, "blocks", top)
        self.refuse(
            self.edit(top, status="delivered"), "can't be “delivered” yet", "Sub", "Blocker"
        )
        self.change(sub, status="delivered")
        self.change(blocker, status="ordered")
        self.refuse(self.edit(top, status="done"), "Blocker")
        self.change(blocker, status="delivered")
        self.change(top, status="ordered")
        self.assertEqual(self.titles(self.wim, "/my-tasks"), ["Top"])
        self.change(top, status="delivered")
        self.assertEqual(self.titles(self.wim, "/my-tasks"), [])
        self.assertEqual(self.titles(self.wim, "/p/HALL/tasks"), [])
        self.assertEqual(len(self.titles(self.wim, "/p/HALL/tasks?status=delivered")), 3)
        self.assertContains(self.wim.get("/p/HALL"), "0 open tasks")
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"parent": top.pk}), "is delivered")


class StepTest(StepsTest):
    def test_everything_or_only_what_is_listed(self):
        task = self.new_task()
        self.assertEqual(len(self.offered(task)), 8)
        self.step("new", "in progress")
        self.step("new", "ordered", "manager")
        self.assertEqual(self.offered(task), ["new", "in progress"])
        self.assertEqual(self.offered(task, self.boss), ["new", "in progress", "ordered"])
        self.assertEqual(len(self.offered(task, self.admin)), 8)
        self.refuse(self.edit(task, status="ordered"), "Only a manager")
        self.refuse(self.edit(task, status="done"), "from “new” to “done”")
        self.refuse(self.edit(task, self.boss, status="done"), "from “new” to “done”")
        self.refuse(self.edit(task, status="nonsense"), "Status")
        self.is_now(task, "new")
        self.change(task, title="Something else")
        self.assertEqual(len(self.offered(self.new_task(type="Defect"))), 8)
        self.change(task, self.boss, status="ordered")
        self.assertEqual(self.offered(task, self.boss), ["ordered"])
        self.change(task, self.admin, status="done")
        for step in Step.objects.all():
            self.admin.post(f"/steps/{step.pk}/remove")
        self.assertEqual(len(self.offered(task)), 8)

    def test_a_refused_page_shows_the_present_status(self):
        self.step("new", "in progress")
        task = self.new_task()
        answer = self.edit(task, status="done", step_comment="My reason", title="My title")
        self.assertContains(answer, '<option value="new" selected>', status_code=422)
        self.assertContains(answer, "My reason</textarea>", status_code=422)
        self.assertContains(answer, 'value="My title"', status_code=422)

    def test_wrong_steps(self):
        self.field("Supplier", for_types=["Purchase"])
        self.step("new", "done")
        entries = {"type": "Task", "old": "new", "new": "ordered", "role": "worker"}
        for wrong, reason in (
            ({"new": "new"}, "different"),
            ({"new": "done"}, "already"),
            ({"new": "done", "role": "manager", "set_percent": "50"}, "100 percent"),
            ({"set_percent": "101"}, "0 to 100"),
            ({"need_field": "Supplier"}, "doesn't have the field"),
            ({"need_field": "nonsense"}, "choose one"),
            ({"give_to": "nonsense"}, "choose one"),
            ({"role": "reader"}, "choose one"),
            ({"type": ""}, "Type"),
        ):
            self.refuse(self.admin.post("/steps", entries | wrong), reason)
        self.assertEqual(Step.objects.count(), 1)

    def test_comment(self):
        self.step("new", "waiting", need_comment="on")
        task = self.new_task()
        self.refuse(self.edit(task, status="waiting"), "needs a comment")
        self.refuse(self.edit(task, self.boss, status="waiting", step_comment=" \n"), "comment")
        self.is_now(task, "new")
        self.assertEqual(task.comments.count(), 0)
        self.assertContains(self.wim.get(f"/t/{task.pk}"), "needs: a comment")
        self.change(task, status="waiting", step_comment="No paint")
        self.assertEqual(
            [(c.author.name, c.text) for c in task.comments.all()], [("wim", "No paint")]
        )
        self.is_now(task, "waiting")
        other = self.new_task()
        self.change(other, self.admin, status="waiting")  # who can do everything
        # A comment without a step isn't lost either.
        version = Task.objects.get(pk=other.pk).version
        self.change(other, step_comment="By the way")
        self.assertEqual(other.comments.get().text, "By the way")
        self.assertEqual(Task.objects.get(pk=other.pk).version, version)

    def test_field(self):
        supplier = self.field("Supplier", for_types=["Purchase"])
        checked = self.field("Checked", "yes/no")
        self.step("new", "ordered", kind="Purchase", need_field="Supplier")
        self.step("ordered", "delivered", kind="Purchase", need_field="due")
        self.step("delivered", "done", kind="Purchase", need_field="Checked")
        task = self.new_task(type="Purchase")
        self.refuse(self.edit(task, status="ordered"), "“Supplier” has to be filled in")
        self.change(task, status="ordered", **{supplier.key: "Smith"})
        self.refuse(self.edit(task, self.boss, status="delivered"), "“Last day”")
        self.change(task, status="delivered", due=day(3))
        self.refuse(self.edit(task, status="done", **{checked.key: "no"}), "“Checked”")
        self.change(task, status="done", **{checked.key: "yes"})

    def test_field_that_the_task_does_not_have(self):
        self.field("Roof type", for_projects="ROOF")
        self.step("new", "ordered", need_field="Roof type")
        self.change(self.new_task(), status="ordered")
        self.refuse(self.edit(self.new_task("ROOF"), status="ordered"), "Roof type")

    def test_field_that_the_person_must_not_know(self):
        secret = self.field("Margin", "number", managers_only="on")
        self.step("new", "ordered", need_field="Margin")
        task = self.new_task()
        answer = self.edit(task, status="ordered")
        self.refuse(answer, "only managers can see")
        self.assertNotContains(answer, "Margin", status_code=422)
        self.assertNotContains(self.wim.get(f"/t/{task.pk}"), "Margin")
        self.change(task, self.boss, **{secret.key: "7"})
        self.change(task, status="ordered")

    def test_result(self):
        price, count = self.field("Price", "number"), self.field("Count", "number")
        self.field("Total", "calculated", first="Price", second="Count", operation="times")
        self.step("new", "ordered", need_field="Total")
        task = self.new_task()
        self.refuse(self.edit(task, status="ordered", **{price.key: "2"}), "“Total”")
        self.change(task, status="ordered", **{price.key: "2", count.key: "3"})
        self.fix("ordered", "Total")
        self.refuse(self.edit(task, **{price.key: "5"}), "Price", "ordered")

    def test_different_person(self):
        self.step("new", "to be checked")
        self.step("to be checked", "done", other_person="on")
        task = self.new_task()
        self.change(task, status="to be checked")
        self.assertIn("done", self.offered(task))
        self.refuse(self.edit(task, status="done"), "different person")
        self.change(task, self.boss, title="Changed by somebody else")
        self.refuse(self.edit(task, status="done"), "different person")
        self.change(task, self.boss, status="done")
        for client, name in ((self.admin, "admin"), (self.boss, "boss")):
            task = self.new_task(client=client, title=name)
            self.change(task, client, status="to be checked")
            self.refuse(self.edit(task, client, status="done"), "different person")
        self.change(task, status="done")
        # Whoever makes a task sets it to "new".
        self.step("new", "in progress", other_person="on")
        task = self.new_task()
        self.refuse(self.edit(task, status="in progress"), "different person")

    def test_two_steps_for_the_same_way(self):
        """A manager can do what a worker can, also with what the worker has to fulfil."""
        self.step("new", "ordered", "worker", need_comment="on", set_percent="10")
        self.step("new", "ordered", "manager", need_field="due", set_percent="20")
        task = self.new_task()
        self.refuse(self.edit(task, self.boss, status="ordered"), "Last day")
        self.refuse(self.edit(task, status="ordered", due=day(1)), "comment")
        self.change(task, self.boss, status="ordered", step_comment="x")
        self.assertEqual(Task.objects.get(pk=task.pk).percent, 10)
        task = self.new_task()
        self.change(task, self.boss, status="ordered", due=day(1))
        self.assertEqual(Task.objects.get(pk=task.pk).percent, 20)

    def test_what_a_step_does(self):
        self.step("new", "ordered", give_to=self.user("boss").pk, set_percent="30")
        self.step("ordered", "to be checked", give_to="whoever made it")
        self.step("to be checked", "waiting", give_to="nobody", set_percent="0")
        task = self.new_task(client=self.admin)  # who isn't a member, but can do everything

        def state():
            now = Task.objects.get(pk=task.pk)
            return now.assignee and now.assignee.name, now.percent

        self.change(task, status="ordered", assignee=self.user("wim").pk, percent="5")
        self.assertEqual(state(), ("boss", 30))
        self.assertTrue(task.watchers.filter(user=self.user("boss")).exists())
        self.assertIn("boss", self.on_page(f"/t/{task.pk}", "change-row")[0] + str(state()))
        self.change(task, status="to be checked")
        self.assertEqual(state(), ("admin", 30))
        self.change(task, status="waiting")
        self.assertEqual(state(), (None, 0))

    def test_nobody_gets_a_task_without_being_able_to_work_on_it(self):
        self.step("new", "ordered", give_to="whoever made it")
        task = self.new_task(assignee=self.user("boss").pk)
        self.hall.memberships.filter(user=self.user("wim")).delete()
        answer = self.edit(task, self.boss, status="ordered")
        self.assertIn("not given to wim", self.notes(answer, self.boss))
        self.assertEqual(Task.objects.get(pk=task.pk).assignee.name, "boss")

    def test_somebody_else_has_changed_the_task(self):
        self.step("new", "ordered")
        self.step("new", "waiting")
        task = self.new_task()
        opened = {"status": "ordered", "step_comment": "My reason", "version": task.version}
        self.change(task, self.boss, status="waiting")
        answer = self.edit(task, **opened)
        self.refuse(answer, "Not saved", status=409)
        self.assertContains(answer, "My reason</textarea>", status_code=409)
        self.assertContains(answer, '<option value="waiting" selected>', status_code=409)
        self.assertEqual(answer.context["not_taken"], [("Status", "ordered")])
        # Or the step isn't possible any more, because the type is another one.
        task = self.new_task(type="Defect")
        opened |= {"version": task.version, "status": "done", "type": "Defect"}
        self.change(task, self.boss, type="Task")
        answer = self.edit(task, **opened)
        self.assertIn(("Status", "done"), answer.context["not_taken"])


class FixedTest(StepsTest):
    def test_nobody_changes_it(self):
        price = self.field("Price", "number")
        urgent = self.field("Paid", "yes/no")
        for name in ("Price", "Paid", "title", "assignee", "priority", "description", "estimate"):
            self.fix("ordered", name)
        self.fix("ordered", "title")  # twice is the same as once
        self.assertEqual(Fixed.objects.count(), 7)
        task = self.new_task(**{price.key: "12.5", urgent.key: "yes"}, estimate="8")
        # On the way there it can still be entered.
        self.change(task, status="ordered", **{price.key: "13"})
        for client in (self.wim, self.boss, self.admin):
            for name, value in (
                (price.key, "14"), (price.key, ""), (urgent.key, "no"), ("title", "x"),
                ("assignee", self.user("wim").pk), ("priority", "high"), ("description", "x"),
                ("estimate", "9"),
            ):  # fmt: skip
                self.refuse(self.edit(task, client, **{name: value}), "as long as", "“ordered”")
        self.refuse(self.edit(task, status="done", **{price.key: "14"}), "Price")
        self.assertEqual(self.values(task), {"Price": "13", "Paid": True})
        # What isn't sent (as from a browser) or is the same stays, and the rest can be changed.
        entries = {"type": "Task", "status": "ordered", "due": day(3)}
        entries["version"] = Task.objects.get(pk=task.pk).version
        self.assertEqual(self.wim.post(f"/t/{task.pk}", entries).status_code, 302)
        self.assertEqual(self.days(task), (None, 3))
        self.change(task, **{price.key: "13,0"})
        page = self.boss.get(f"/t/{task.pk}").content.decode()
        for name in ("title", "description", "assignee", "priority", "estimate"):
            self.assertRegex(page, rf'data-testid="{name}"[^>]* disabled')
        self.assertRegex(page, r'data-field="Price"[^>]* disabled')
        self.assertNotIn('<input type="hidden" name="' + urgent.key, page)
        self.assertEqual(
            self.wim.post(f"/t/{task.pk}/comments", {"comment": "Still possible"}).status_code, 302
        )
        self.change(task, status="done")
        self.change(task, **{price.key: "14"})

    def test_remove(self):
        self.fix("new", "title")
        task = self.new_task()
        self.refuse(self.edit(task, title="x"), "Title")
        self.admin.post(f"/steps/fixed/{Fixed.objects.get().pk}/remove")
        self.change(task, title="x")

    def test_new_rules_do_not_lock_the_rest(self):
        price = self.field("Price", "number")
        task = self.new_task()
        self.change(task, status="ordered")
        self.fix("ordered", "Price")
        self.admin.post(
            f"/fields/{price.pk}", {"name": "Price", "kind": "number", "required": "on"}
        )
        self.change(task, title="Can still be changed")

    def test_steps_change_it_and_others_do_not(self):
        self.fix("ordered", "assignee")
        self.fix("ordered", "start")
        self.step("ordered", "to be checked", give_to=self.user("boss").pk)
        first = self.new_task(due=day(5))
        second = self.new_task(title="Second", start=day(6), due=day(7))
        self.linked(second, "follows", first)
        self.change(second, self.admin, status="ordered")
        self.refuse(self.edit(first, due=day(8)), "Second", "fixed")
        self.assertEqual(self.days(second), (6, 7))
        self.change(second, status="to be checked")
        self.assertEqual(Task.objects.get(pk=second.pk).assignee.name, "boss")
        self.change(first, due=day(8))
        self.assertEqual(self.days(second), (9, 10))


class ParentTest(StepsTest):
    def test_last_open_subtask(self):
        self.after_subtasks("to be checked")
        top = self.new_task(title="Top")
        a, b = self.new_task(parent=top.pk), self.new_task(parent=top.pk)
        opened = Task.objects.get(pk=top.pk).version
        self.change(a, status="done")
        self.is_now(top, "new")
        answer = self.edit(b, status="delivered")
        self.is_now(top, "to be checked")
        self.assertIn("“Top” is now “to be checked”", self.notes(answer))
        rows = self.on_page(f"/t/{top.pk}", "change-row")
        self.assertRegex(" | ".join(rows), "the system Status new to be checked")
        self.assertGreater(Task.objects.get(pk=top.pk).version, opened)
        self.refuse(self.edit(top, version=opened, title="x"), "Not saved", status=409)
        # And open again
        self.change(top, status="done")
        self.change(b, status="waiting")
        self.is_now(top, "in progress")
        self.assertEqual(self.sums(top)[2], 50)
        self.assertRegex(
            " | ".join(self.on_page(f"/t/{top.pk}", "change-row")), "the system Status done in pro"
        )

    def test_only_if_somebody_could_do_it(self):
        self.after_subtasks("to be checked")
        self.step("new", "in progress")
        top = self.new_task()
        sub = self.new_task(parent=top.pk)
        self.change(sub, self.admin, status="done")
        self.is_now(top, "new")
        self.change(sub, self.admin, status="new")
        # A step of managers is enough, whatever it demands; and it does what it does.
        self.step(
            "new", "to be checked", "manager", need_comment="on", need_field="assignee",
            give_to=self.user("boss").pk,
        )  # fmt: skip
        self.change(sub, self.admin, status="cancelled")
        self.is_now(top, "to be checked")
        self.assertEqual(Task.objects.get(pk=top.pk).assignee.name, "boss")

    def test_whose_type(self):
        self.after_subtasks("to be checked", "Defect")
        top = self.new_task(type="Defect")
        sub = self.new_task(parent=top.pk)
        self.change(sub, status="done")
        self.is_now(top, "to be checked")
        page = self.admin.get("/steps")  # shows what is set
        self.assertContains(page, '<option value="to be checked" selected>')
        self.after_subtasks("", "Defect")
        self.change(sub, status="new")
        self.change(top, status="new")
        self.change(sub, status="done")
        self.is_now(top, "new")

    def test_through_all_levels(self):
        self.after_subtasks("delivered")
        top = self.new_task(title="Top")
        middle = self.new_task(title="Middle", parent=top.pk)
        low = self.new_task(parent=middle.pk)
        blocker = self.new_task()
        self.linked(blocker, "blocks", top)
        self.change(low, status="done")
        self.is_now(middle, "delivered")
        self.is_now(top, "new")  # it is still blocked
        self.change(low, status="new")
        self.is_now(middle, "in progress")
        Relation.objects.all().delete()
        self.change(low, status="cancelled")
        self.is_now(middle, "delivered")
        self.is_now(top, "delivered")
        self.change(low, status="in progress")
        for task in (middle, top):
            self.is_now(task, "in progress")

    def test_nothing_else_moves_it(self):
        self.after_subtasks("to be checked")
        top = self.new_task()
        a, b = self.new_task(parent=top.pk), self.new_task(parent=top.pk)
        self.change(a, status="done")
        self.change(a, title="x")
        self.change(b, parent="")
        self.is_now(top, "new")
        cancelled = self.new_task()
        sub = self.new_task(parent=cancelled.pk)
        self.change(cancelled, status="cancelled")
        self.change(sub, status="done")
        self.is_now(cancelled, "cancelled")
        self.change(sub, status="new")
        self.is_now(cancelled, "in progress")

    def test_done_has_100_percent(self):
        self.after_subtasks("done")
        top = self.new_task()
        self.change(self.new_task(parent=top.pk), status="cancelled")
        self.is_now(top, "done")
        self.assertEqual(self.sums(top)[2], 100)

    def test_the_system_is_nobody(self):
        """A different person: everybody is different from the system."""
        self.after_subtasks("to be checked")
        self.step("new", "to be checked")
        self.step("new", "done")
        self.step("to be checked", "done", other_person="on")
        top = self.new_task()
        self.change(self.new_task(parent=top.pk), status="done")
        self.change(top, status="done")


class DaysTest(StepsTest):
    def go_back(self, days):
        """As if everything until now had happened so many days earlier"""
        for stay in Stay.objects.all():
            Stay.objects.filter(pk=stay.pk).update(begin=stay.begin - timedelta(days=days))

    def test_days(self):
        task = self.new_task()
        self.assertEqual(self.on_page(f"/t/{task.pk}", "duration-row"), ["new: 0 days"])
        self.go_back(3)
        self.change(task, status="waiting")
        self.go_back(1)
        self.change(task, status="new")
        self.go_back(2)
        self.change(task, title="This doesn't count as a new beginning")
        rows = ["new: 5 days", "waiting: 1 day"]
        self.assertEqual(self.on_page(f"/t/{task.pk}", "duration-row", self.guest), rows)
        self.assertEqual(self.on_page(f"/t/{task.pk}", "days"), ["5", "1"])
        self.assertEqual(self.on_page("/p/HALL/tasks", "days"), ["2"])
        self.assertEqual(self.on_page("/search?search=count", "days"), ["2"])
        copy = self.wim.post(f"/t/{task.pk}/copy").url
        self.assertEqual(self.on_page(copy, "duration-row"), ["new: 0 days"])


class WayTest(StepsTest):
    def cells(self, kind):
        page = self.guest.get(f"/way/{kind}").content.decode()
        found = re.findall(
            r'data-testid="step-cell" data-from="([^"]*)" data-to="([^"]*)"[^>]*>(.*?)</td>', page
        )
        return {(old, new): text for old, new, text in found}

    def test_table(self):
        cells = self.cells("Defect")
        self.assertEqual(len(cells), 64)
        self.assertEqual({c for (a, b), c in cells.items() if a != b}, {"worker"})
        self.assertEqual({c for (a, b), c in cells.items() if a == b}, {""})
        self.step("new", "ordered", kind="Defect")
        self.step("new", "ordered", "manager", kind="Defect")
        self.step("ordered", "to be checked", "manager", kind="Defect")
        cells = {way: text for way, text in self.cells("defect").items() if text}
        self.assertEqual(
            cells, {("new", "ordered"): "worker", ("ordered", "to be checked"): "manager"}
        )
        self.assertEqual(self.guest.get("/way/Nonsense").status_code, 404)
        self.admin.post("/types", {"name": "A/B? 100% #1"})
        self.assertEqual(self.guest.get("/way/A/B%3F%20100%25%20%231").status_code, 200)
        self.assertContains(self.guest.get("/way/Defect"), "/way/A/B%3F%20100%25%20%231")


class HistoryTest(StepsTest):
    def test_no_step_without_a_stay(self):
        self.after_subtasks("done")
        top = self.new_task()
        sub = self.new_task(parent=top.pk)
        for status in ("done", "waiting", "cancelled"):
            self.change(sub, status=status)
        for task in (top, sub):
            stays = [stay.status.name for stay in task.stays.all()]
            changes = Change.objects.filter(task=task, field="status").order_by("pk")
            self.assertEqual(stays, ["new", *(change.new for change in changes)])
