"""Subtasks, dependencies, checklist, watching, copying, deleting. Run: ./test.sh"""

import re
from datetime import date
from html import unescape
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile

from tasks.fields import entries_of
from tasks.models import Relation, Task

from .test_rules import FILES, TASK, RuleTest


def day(number):
    return f"2027-05-{number:02}"


class StructureTest(RuleTest):
    def new_task(self, *args, status=None, **fields):
        """A new task is always “new”; it gets another status afterwards."""
        task = super().new_task(*args, **fields)
        if status:
            self.change(task, fields.get("client"), status=status)
            task.refresh_from_db()
        return task

    def edit(self, task, client=None, **fields):
        """Like a person: opens the page and saves it with these changes."""
        task = Task.objects.get(pk=getattr(task, "pk", task))
        entries = entries_of(task) | {"version": task.version}
        if task.subtasks.exists():
            for name in ("start", "due", "percent", "estimate"):
                del entries[name]
        return (client or self.wim).post(f"/t/{task.pk}", entries | fields)

    def change(self, task, client=None, **fields):
        answer = self.edit(task, client, **fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def refuse(self, answer, *reasons, status=422):
        self.assertEqual(answer.status_code, status)
        for reason in reasons:
            self.assertIn(reason, unescape(self.error(answer) or ""))

    def relate(self, task, relation, other, gap="", client=None):
        return (client or self.wim).post(
            f"/t/{task.pk}/relations",
            {"relation": relation, "other": getattr(other, "pk", other), "gap": gap},
        )

    def linked(self, *args, **kwargs):
        answer = self.relate(*args, **kwargs)
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def days(self, task):
        task = Task.objects.get(pk=task.pk)
        return tuple(d and (d - date(2027, 4, 30)).days for d in (task.start, task.due))

    def sums(self, task):
        task = Task.objects.get(pk=task.pk)
        return self.days(task) + (task.percent, task.estimate and float(task.estimate))

    def on_page(self, address, testid, client=None):
        page = (client or self.wim).get(address).content.decode()
        found = re.findall(rf'<(\w+)[^>]*data-testid="{testid}"[^>]*>(.*?)</\1>', page, re.DOTALL)
        return [" ".join(unescape(re.sub("<[^>]+>", " ", text)).split()) for _, text in found]


class SubtaskTest(StructureTest):
    def test_calculated_through_all_levels(self):
        roof = self.new_task(title="Roof", start=day(1), due=day(2), percent="90", estimate="5")
        front = self.new_task(title="Front", parent=roof.pk)
        self.assertEqual(self.sums(roof), (None, None, 0, None))
        self.new_task(parent=front.pk, start=day(5), due=day(9), estimate="3", percent="100")
        b = self.new_task(parent=front.pk, start=day(3), due=day(6))
        self.assertEqual(self.sums(front), (3, 9, 75, 3))
        self.assertEqual(self.sums(roof), (3, 9, 75, 3))
        c = self.new_task(parent=roof.pk, start=day(20), due=day(21), estimate="1.5", percent="10")
        self.assertEqual(self.sums(roof), (3, 21, 53, 4.5))  # (3 * 75 + 1.5 * 10) / 4.5
        self.change(c, status="cancelled")
        self.assertEqual(self.sums(roof), (3, 9, 75, 4.5))
        self.change(b, parent="")
        self.assertEqual(self.sums(roof), (5, 9, 100, 4.5))
        self.assertEqual(self.on_page(f"/t/{b.pk}", "way-up"), [])
        self.assertEqual(self.on_page(f"/t/{front.pk}", "way-up"), ["Roof"])

    def test_rounding(self):
        top = self.new_task()
        for percent in (0, 1):
            self.new_task(parent=top.pk, percent=percent)
        self.assertEqual(self.sums(top)[2], 1)  # 0.5 is rounded up
        for hours, percent, expected in (("0", 50, 50), ("0", 100, 75), ("2", 10, 10)):
            top = self.new_task() if expected == 50 else top
            self.new_task(parent=top.pk, estimate=hours, percent=percent)
            self.assertEqual(self.sums(top)[2], expected)

    def test_missing_days_never_end_before_they_begin(self):
        top = self.new_task()
        self.new_task(parent=top.pk, start=day(10))
        self.new_task(parent=top.pk, due=day(5))
        self.assertEqual(self.days(top), (5, 10))

    def test_large_sums(self):
        top = self.new_task()
        for _ in range(11):
            self.new_task(parent=top.pk, estimate="999999.99")
        self.assertEqual(self.sums(top)[3], 10999999.89)
        self.change(top, title="Large")
        self.change(top, title="Larger", estimate="10999999.89")

    def test_calculated_fields_cannot_be_typed(self):
        top = self.new_task()
        self.new_task(parent=top.pk, start=day(3), due=day(4), estimate="8", percent="20")
        page = self.wim.get(f"/t/{top.pk}").content.decode()
        for name in ("start", "due", "estimate", "percent"):
            field = re.search(rf'<input[^>]*data-testid="{name}"[^>]*>', page)[0]
            self.assertIn("disabled", field)
        self.refuse(self.edit(top, start=day(1)), "calculated")
        self.refuse(self.edit(top, percent="99"), "calculated")
        self.change(top, start=day(3), percent="20", title="Same values are fine")
        self.assertEqual(self.sums(top), (3, 4, 20, 8))
        self.assertEqual(self.on_page(f"/t/{top.pk}", "percent", self.rita), ["20"])

    def test_not_under_itself(self):
        a = self.new_task()
        b = self.new_task(parent=a.pk)
        c = self.new_task(parent=b.pk)
        self.refuse(self.edit(a, parent=a.pk), "own parent")
        self.refuse(self.edit(a, parent=c.pk), "inside")
        self.refuse(self.edit(a, parent=b.pk), "inside")
        other = self.new_task("ROOF")
        for wrong in (other.pk, 999, "9" * 30, "x", "-1"):
            self.refuse(self.edit(a, parent=wrong), "Parent task")
        self.assertIsNone(Task.objects.get(pk=a.pk).parent)
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"parent": 999}), "no task 999")

    def test_done_only_when_the_subtasks_are(self):
        top = self.new_task(title="Top")
        middle = self.new_task(title="Middle", parent=top.pk)
        low = self.new_task(title="Low", parent=middle.pk)
        self.refuse(self.edit(top, status="done"), "Middle", "Low")
        self.change(middle, status="cancelled")
        self.refuse(self.edit(top, status="done"), "Low")
        self.change(low, status="done")
        self.change(middle, status="done")
        self.change(top, status="done")
        self.assertEqual(self.sums(top)[2], 100)
        # And it stays true afterwards.
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"parent": top.pk}), "Top", "done")
        loose = self.new_task()
        self.refuse(self.edit(loose, parent=top.pk), "Top")
        self.change(top, status="in progress")
        self.change(loose, parent=top.pk)
        self.assertEqual(self.sums(top)[2], 50)

    def test_all_cancelled(self):
        top = self.new_task()
        sub = self.new_task(parent=top.pk, start=day(1), due=day(2), percent="50", estimate="4")
        self.change(sub, status="cancelled")
        self.assertEqual(self.sums(top), (None, None, 0, 4))
        self.change(top, status="done")
        self.assertEqual(self.sums(top)[2], 100)

    def test_open_form_when_a_task_gets_or_loses_subtasks(self):
        top = self.new_task(start=day(1), due=day(2))
        opened = entries_of(top) | {"version": top.version}
        sub = self.new_task(parent=top.pk, start=day(8), due=day(9))
        answer = self.wim.post(f"/t/{top.pk}", opened | {"due": day(20), "title": "New title"})
        self.refuse(answer, "Not saved", status=409)
        self.assertEqual(answer.context["not_taken"], [("Last day", day(20))])
        self.assertContains(answer, 'value="New title"', status_code=409)
        self.assertContains(answer, f'value="{day(8)}"', status_code=409)
        top.refresh_from_db()
        opened = {"title": "x", "type": "Task", "priority": "low", "status": "new"}
        opened["version"] = top.version
        self.change(sub, parent="")
        self.refuse(self.wim.post(f"/t/{top.pk}", opened), "Not saved", status=409)
        self.assertEqual(self.days(top), (8, 9))  # stays, and can be typed again
        self.change(top, due=day(10))

    def test_progress_below_does_not_disturb_who_edits_the_parent(self):
        top = self.new_task()
        sub = self.new_task(parent=top.pk)
        top.refresh_from_db()
        opened = {"version": top.version, "status": "new", "title": "New title"}
        self.change(sub, percent="40", due=day(9))
        self.assertRedirects(self.wim.post(f"/t/{top.pk}", TASK | opened), f"/t/{top.pk}")
        self.assertEqual(self.sums(top), (None, 9, 40, None))

    def test_rows_and_way(self):
        a = self.new_task(title="A & B")
        b = self.new_task(title="Second", parent=a.pk)
        c = self.new_task(title="Third", parent=b.pk)
        self.assertEqual(self.on_page(f"/t/{c.pk}", "way-up"), ["A & B", "Second"])
        self.assertEqual(len(self.on_page(f"/t/{a.pk}", "subtask-row")), 1)
        self.assertEqual(self.titles(self.rita, f"/t/{a.pk}"), ["Second"])


class DependencyTest(StructureTest):
    def test_blocks(self):
        a, b = self.new_task(title="Scaffold"), self.new_task(title="Tiles")
        self.linked(a, "blocks", b)
        self.refuse(self.edit(b, status="done"), "Scaffold")
        self.change(b, status="in progress")
        self.assertIn("Tiles", self.on_page(f"/t/{a.pk}", "relation-row")[0])
        self.assertIn("Scaffold", self.on_page(f"/t/{b.pk}", "relation-row")[0])
        self.change(a, status="cancelled")
        self.change(b, status="done")

    def test_chain_moves_later_and_never_earlier(self):
        a = self.new_task(start=day(1), due=day(3))
        b = self.new_task(start=day(4), due=day(5))
        c = self.new_task(start=day(10), due=day(10))
        d = self.new_task()
        self.linked(b, "follows", a)
        self.linked(b, "followed by", c, gap=2)
        self.linked(d, "follows", c)
        self.assertEqual((self.days(b), self.days(c)), ((4, 5), (10, 10)))
        self.change(a, due=day(6))
        self.assertEqual((self.days(b), self.days(c)), ((7, 8), (11, 11)))
        self.change(a, due=day(2))
        self.assertEqual((self.days(b), self.days(c)), ((7, 8), (11, 11)))
        self.assertEqual(self.days(d), (None, None))
        history = [(x.field, x.new) for x in Task.objects.get(pk=b.pk).changes.all()]
        self.assertEqual(sorted(history), [("due", day(8)), ("start", day(7))])
        self.refuse(self.edit(c, start=day(10)), day(11))
        self.change(c, start=day(11), due=day(20))

    def test_moved_task_cannot_be_overwritten_by_an_open_form(self):
        a, b = (self.new_task(start=day(1), due=day(1)) for _ in "ab")
        self.linked(b, "follows", a)
        b.refresh_from_db()
        opened = entries_of(b) | {"version": b.version}
        self.change(a, due=day(9))
        self.refuse(self.wim.post(f"/t/{b.pk}", opened), "Not saved", status=409)

    def test_adding_moves_what_starts_too_early(self):
        a = self.new_task(start=day(1), due=day(5))
        b = self.new_task(start=day(2), due=day(4))
        only_due = self.new_task(due=day(3))
        self.linked(b, "follows", a, gap=1)
        self.linked(only_due, "follows", a)
        self.assertEqual((self.days(b), self.days(only_due)), ((7, 9), (None, 6)))
        self.refuse(self.edit(only_due, due=day(5)), day(6))

    def test_diamond_and_two_reasons(self):
        a, b, c, d = (self.new_task(start=day(1), due=day(1)) for _ in "abcd")
        for first, second, gap in ((a, d, 0), (b, d, 5), (a, b, 0), (a, c, 1), (c, d, 9)):
            self.linked(second, "follows", first, gap=gap)
        self.assertEqual([self.days(t)[0] for t in (b, c, d)], [2, 3, 13])
        self.change(a, due=day(3))
        self.assertEqual([self.days(t)[0] for t in (b, c, d)], [4, 5, 15])
        self.refuse(self.edit(d, start=day(14)), day(15), str(c.pk))

    def test_with_subtasks(self):
        first = self.new_task(title="First")
        inner = self.new_task(parent=first.pk, start=day(1), due=day(2))
        then = self.new_task(title="Then")
        x = self.new_task(parent=then.pk, start=day(3), due=day(4))
        y = self.new_task(parent=then.pk, start=day(6), due=day(8))
        last = self.new_task(start=day(9), due=day(9))
        self.linked(then, "follows", first)
        self.linked(y, "follows", x)
        self.linked(last, "follows", then)
        self.change(inner, due=day(4))
        self.assertEqual(self.days(then), (5, 10))
        self.assertEqual([self.days(t) for t in (x, y, last)], [(5, 6), (8, 10), (11, 11)])
        # A subtask can't begin before what its parent follows has ended.
        self.refuse(self.edit(x, start=day(4)), day(5), "First")
        answer = self.wim.post("/p/HALL/new-task", TASK | {"parent": then.pk, "start": day(1)})
        self.refuse(answer, day(5))
        self.assertEqual(Task.objects.count(), 6)
        # Moved in without typing days: it moves, like everything that follows.
        loose = self.new_task(start=day(1), due=day(2))
        self.change(loose, parent=then.pk)
        self.assertEqual(self.days(loose), (5, 6))

    def test_circles(self):
        for relation in ("follows", "blocks"):
            a, b, c = (self.new_task(title=t, start=day(1), due=day(1)) for t in "abc")
            self.linked(a, relation, b)
            self.linked(b, relation, c)
            self.refuse(self.relate(c, relation, a), "circle")
            self.refuse(self.relate(b, relation, a), "circle")
            self.refuse(self.relate(a, relation, a), "itself")
            self.refuse(self.relate(a, relation, b), "already")
            # Round about, through parents and subtasks
            sub = self.new_task(parent=a.pk)
            self.refuse(self.relate(a, relation, sub), "circle")
            self.refuse(self.edit(c, parent=a.pk), "circle")
        self.assertEqual(Relation.objects.count(), 4)

    def test_subtasks_of_one_parent_around_another_task(self):
        top = self.new_task()
        a, b = (self.new_task(parent=top.pk, start=day(1), due=day(1)) for _ in "ab")
        between = self.new_task(start=day(1), due=day(3))
        self.linked(between, "follows", a)
        self.linked(b, "follows", between)
        self.assertEqual([self.days(t) for t in (between, b, top)], [(2, 4), (5, 5), (1, 5)])

    def test_between_projects(self):
        a = self.new_task("ROOF", title="Secret beam", start=day(1), due=day(1))
        b = self.new_task(start=day(5), due=day(5))
        self.join(self.hall, "guest", "manager")
        self.refuse(self.relate(b, "follows", a, client=self.guest), "no task")
        self.join(self.roof, "guest", "reader")
        self.refuse(self.relate(b, "follows", a, client=self.guest), "change", status=403)
        self.linked(b, "follows", a)
        self.linked(b, "blocked by", a)
        self.assertNotIn('data-testid="remove"', self.guest.get(f"/t/{b.pk}").content.decode())
        address = f"/t/{b.pk}/relations/{Relation.objects.first().pk}/remove"
        self.assertEqual(self.guest.post(address).status_code, 403)
        self.roof.memberships.filter(user=self.user("guest")).delete()
        page = self.guest.get(f"/t/{b.pk}")
        self.assertNotContains(page, "Secret")
        self.assertNotContains(page, "relation-row")
        answer = self.edit(b, client=self.guest, start=day(1), status="done")
        self.refuse(answer, day(2), "can't see")
        self.assertNotContains(answer, "Secret", status_code=422)
        self.change(a, due=day(7))
        self.assertEqual(self.days(b), (8, 8))
        self.wim.post(address)
        self.assertEqual(Relation.objects.count(), 1)

    def test_what_is_refused(self):
        a, b = self.new_task(), self.new_task()
        for relation, other, gap, reason in (
            ("follows", "", "", "number"),
            ("follows", "x", "", "number"),
            ("follows", 999, "", "no task 999"),
            ("follows", b.pk, "-1", "gap"),
            ("follows", b.pk, "x", "gap"),
            ("blocks", b.pk, "3", "gap"),
            ("likes", b.pk, "", "choose"),
        ):
            self.refuse(self.relate(a, relation, other, gap), reason)
        self.assertEqual(self.relate(a, "follows", b, client=self.rita).status_code, 403)

    def test_end_of_the_calendar(self):
        a = self.new_task(start=day(1), due=day(1))
        b = self.new_task(start=day(2), due=day(2))
        self.linked(a, "followed by", b)
        self.refuse(self.edit(a, due="9999-12-31"), "9999")
        self.assertEqual(self.days(a), (1, 1))

    def test_cancelled_task_holds_up_nobody_until_it_is_taken_up_again(self):
        a = self.new_task(start=day(1), due=day(9))
        b = self.new_task(start=day(20), due=day(21))
        self.linked(b, "follows", a)
        self.change(a, status="cancelled")
        self.change(b, start=day(1), due=day(2))
        self.change(a, status="new")
        self.assertEqual(self.days(b), (10, 11))


class SmallThingsTest(StructureTest):
    def test_checklist(self):
        task = self.new_task()
        self.assertEqual(self.on_page("/p/HALL/tasks", "check-count"), [])
        for text in ("Hooks", "Rope", "Net"):
            self.wim.post(f"/t/{task.pk}/checks", {"check_text": text})
        self.refuse(self.wim.post(f"/t/{task.pk}/checks", {"check_text": " "}), "Write")
        first, second, _ = task.checklist.all()
        for point in (first, second):
            answer = self.wim.post(f"/t/{task.pk}/checks/{point.pk}", {"checked": "1"})
            self.assertEqual(answer.status_code, 204)
        self.wim.post(f"/t/{task.pk}/checks/{first.pk}", {"checked": "0"})
        for address in (f"/t/{task.pk}", "/p/HALL/tasks"):
            self.assertEqual(self.on_page(address, "check-count"), ["1 of 3"])
        self.wim.post(f"/t/{task.pk}/checks/{first.pk}/remove")
        self.assertEqual(self.on_page("/p/HALL/tasks", "check-count"), ["1 of 2"])
        for address in ("", f"/{second.pk}", f"/{second.pk}/remove"):
            answer = self.rita.post(f"/t/{task.pk}/checks{address}", {"check_text": "x"})
            self.assertEqual(answer.status_code, 403)
        other = self.new_task()
        self.assertEqual(self.wim.post(f"/t/{other.pk}/checks/{second.pk}").status_code, 404)

    def test_watching(self):
        task = self.new_task(assignee=self.user("wim").pk)
        rows = lambda client=None: self.on_page(f"/t/{task.pk}", "watcher-row", client)
        self.assertEqual(rows(), ["wim"])
        self.rita.post(f"/t/{task.pk}/watch")
        self.rita.post(f"/t/{task.pk}/watch")
        self.assertEqual(rows(self.guest), ["rita", "wim"])
        self.wim.post(f"/t/{task.pk}/unwatch")
        self.change(task, client=self.admin, title="x")
        self.assertEqual(rows(), ["rita"])  # nobody is made to watch again by any change
        self.join(self.hall, "guest", "worker")
        self.change(task, assignee=self.user("guest").pk)
        self.assertEqual(rows(), ["guest", "rita"])
        hidden = self.new_task("ROOF")
        self.assertEqual(self.guest.post(f"/t/{hidden.pk}/watch").status_code, 404)

    def test_copy(self):
        me = self.user("rita")
        self.join(self.hall, "rita", "worker")
        outer = self.new_task(title="Outer")
        task = self.new_task(title="T" * 250, parent=outer.pk, description="d", type="Defect")
        sub = self.new_task(
            title="Sub",
            parent=task.pk,
            estimate="2",
            start=day(1),
            due=day(2),
            percent="50",
            priority="urgent",
            assignee=self.user("wim").pk,
        )
        low = self.new_task(title="Low", parent=sub.pk, estimate="3", start=day(1), due=day(1))
        self.wim.post(f"/t/{task.pk}/comments", {"comment": "x"})
        self.wim.post(f"/t/{task.pk}/files", {"file": SimpleUploadedFile("a.txt", b"a")})
        self.wim.post(f"/t/{low.pk}/checks", {"check_text": "Nail"})
        point = low.checklist.get()
        self.wim.post(f"/t/{low.pk}/checks/{point.pk}", {"checked": "1"})
        self.change(low, status="done")
        answer = self.rita.post(f"/t/{task.pk}/copy")
        copy = Task.objects.get(pk=answer.url.removeprefix("/t/"))
        self.assertEqual(copy.title, ("Copy of " + "T" * 250)[:250])
        self.assertEqual((copy.description, copy.type.name, copy.parent), ("d", "Defect", outer))
        self.assertEqual(self.sums(copy), (None, None, 0, 3))
        self.assertFalse(copy.comments.exists() or copy.attachments.exists())
        copied_sub = copy.subtasks.get()
        self.assertEqual((copied_sub.title, copied_sub.priority), ("Sub", "urgent"))
        copied_low = copied_sub.subtasks.get()
        self.assertEqual(
            (copied_low.status.name, copied_low.percent, copied_low.start), ("new", 0, None)
        )
        self.assertEqual(
            [(p.text, p.checked) for p in copied_low.checklist.all()], [("Nail", False)]
        )
        self.assertEqual([w.user for w in copied_low.watchers.all()], [me])
        self.assertEqual(self.sums(task), (1, 1, 100, 3))
        self.change(copy, status="cancelled")
        self.change(copied_low, status="cancelled")
        self.change(copied_sub, status="cancelled")
        for done in (sub, task, outer):
            self.change(done, status="done")
        answer = self.wim.post(f"/t/{sub.pk}/copy")
        self.assertIsNone(Task.objects.get(pk=answer.url.removeprefix("/t/")).parent)
        self.assertEqual(self.guest.post(f"/t/{task.pk}/copy").status_code, 403)

    def test_delete(self):
        top = self.new_task(title="Top")
        middle = self.new_task(parent=top.pk)
        subs = [self.new_task(parent=middle.pk, start=day(d), due=day(d)) for d in (3, 4)]
        other = self.new_task(start=day(5), due=day(5))
        self.linked(other, "follows", middle)
        self.linked(other, "blocked by", middle)
        self.wim.post(f"/t/{middle.pk}/files", {"file": SimpleUploadedFile("a.txt", b"a")})
        file = Path(FILES) / middle.attachments.get().file.name
        self.assertTrue(file.exists())
        self.refuse(self.wim.post(f"/t/{middle.pk}/delete"), "manager", status=403)
        self.assertNotIn("delete-task", self.wim.get(f"/t/{middle.pk}").content.decode())
        self.join(self.hall, "wim", "manager")
        self.assertIn("delete-task", self.wim.get(f"/t/{middle.pk}").content.decode())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.wim.post(f"/t/{middle.pk}/delete"), f"/t/{top.pk}")
        self.assertTrue(file.exists())  # in the bin, see test_task_bin
        self.assertEqual(self.wim.get(f"/t/{middle.pk}").status_code, 404)
        self.assertEqual({s.pk for s in top.subtasks.all()}, {s.pk for s in subs})
        self.assertEqual(self.days(top), (3, 4))
        self.assertFalse(Relation.objects.exists())
        for sub in subs:
            self.wim.post(f"/t/{sub.pk}/delete")
        self.assertRedirects(self.wim.post(f"/t/{top.pk}/delete"), "/p/HALL/tasks")
