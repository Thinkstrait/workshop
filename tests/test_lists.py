"""The list of tasks: views, filters, order, groups, files, changing many. Run: ./test.sh"""

import csv
import io
import re
from datetime import timedelta
from html import unescape
from urllib.parse import urlencode

from django.test import Client
from django.utils import timezone

from custom.models import Status
from projects.models import Project
from tasks.models import SavedView, Task

from .test_custom import CustomTest
from .test_structure import day

LIST = "/p/HALL/tasks"


class ListTest(CustomTest):
    def get(self, client=None, base=LIST, **query):
        """The keywords with _ like in the form; "is_1" and so on."""
        answer = (client or self.wim).get(f"{base}?{urlencode(query)}")
        self.assertEqual(answer.status_code, 200)
        return answer

    def letters(self, client=None, base=LIST, **query):
        """The titles on the page in their order. The tests use titles of one letter."""
        page = self.get(client, base, **query).content.decode()
        return "".join(re.findall(r'data-testid="open"[^>]*>(.*?)</a>', page))

    def where(self, field, comparison, value="", client=None, **query):
        query = {"status": "all", "field_1": field, "is_1": comparison, "value_1": value} | query
        return self.letters(client, **query)

    def cells(self, client=None, base=LIST, **query):
        """For each task {column: text}"""
        page = self.get(client, base, **query).content.decode()
        cell = r'data-testid="cell" data-column="([^"]*)">(.*?)</span>\s*(?:<|%)'
        return [
            {
                unescape(a): unescape(re.sub("<[^>]*>", "", b)).strip()
                for a, b in re.findall(cell, row, re.DOTALL)
            }
            for row in page.split('data-testid="task-row"')[1:]
        ]

    def groups(self, client=None, base=LIST, **query):
        """[(name, count, sum)] and the total"""
        page = self.get(client, base, **query).content.decode()
        text = lambda testid, part: re.search(rf'data-testid="{testid}">([^<]*)<', part)[1]
        rows = [
            (
                unescape(re.search('group-name">([^<]*)<', row)[1]),
                text("group-count", row),
                text("group-sum", row),
            )
            for row in page.split('data-testid="group-row"')[1:]
        ]
        return rows, (text("total-count", page), text("total-sum", page))

    def file(self, client=None, base=LIST, **query):
        answer = (client or self.wim).get(f"{base}.csv?{urlencode(query)}")
        self.assertEqual(answer.status_code, 200)
        return list(csv.reader(io.StringIO(answer.content.decode("utf-8-sig"))))

    def store(self, name, client=None, base=LIST, expected=302, more=None, **query):
        entries = {"view_name": name, "query": urlencode(query)} | (more or {})
        answer = (client or self.boss).post(f"{base}/views", entries)
        self.assertEqual(answer.status_code, expected, self.error(answer))
        return answer

    def pick(self, tasks, client=None, base=LIST, **changes):
        """Changes them and returns {title: reason} of those that failed."""
        picks = [f"{task.pk}-{task.version}" for task in tasks]
        answer = (client or self.wim).post(f"{base}/change", {"pick": picks} | changes)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        self.after = (client or self.wim).get(answer.url).content.decode()
        rows = re.findall(r'data-testid="failed-row">(.*?)</p>', self.after, re.DOTALL)
        found = {}
        for row in rows:
            title, reason = unescape(re.sub("<[^>]*>", "", row)).split(": ", 1)
            found[title.rsplit(" (", 1)[0]] = reason
        return found

    def quick(self, task, client=None, **entries):
        entries = {"version": task.version} | entries
        return (client or self.wim).post(f"/t/{task.pk}/quick", entries)

    def fresh(self, *tasks):
        found = [Task.objects.get(pk=task.pk) for task in tasks]
        return found if len(found) > 1 else found[0]


class ColumnTest(ListTest):
    def test_which_and_in_which_order(self):
        own = self.field("Length, in m", "number")
        task = self.new_task(title="a", due=day(4), estimate="2.50", **{own.key: "3"})
        self.assertEqual(
            self.cells(columns="due, TITLE,number,Length, in m,estimate,nonsense,due,percent"),
            [
                {"due": day(4), "title": "a", "number": str(task.pk), "Length, in m": "3",
                 "estimate": "2.5", "percent": "0"}
            ],
        )  # fmt: skip
        self.assertEqual(
            list(self.cells(columns="due,title")[0]) + list(self.cells(columns="title,due")[0]),
            ["due", "title", "title", "due"],
        )
        self.assertContains(self.get(columns="title,nonsense"), "left out")
        self.assertNotContains(self.get(columns="title,nonsense"), "nonsense")

    def test_as_before_without_columns(self):
        self.new_task(title="a", assignee=self.user("wim").pk)
        names = "number title type status days%priority assignee due percent".replace(
            "%", " in status "
        )
        expected = ["number", "title", "type", "status", "days in status", "priority", "assignee",
                    "due", "percent"]  # fmt: skip
        self.assertEqual(" ".join(expected), names)
        self.assertEqual(list(self.cells()[0]), expected)
        for testid, text in (
            ("number", None),
            ("assignee", "wim"),
            ("days", "0"),
            ("status", "new"),
        ):
            self.assertIn(text or str(Task.objects.get().pk), self.on_page(LIST, testid))

    def test_own_field_with_the_name_of_another_column(self):
        own = self.field("title")
        self.new_task(title="a", **{own.key: "mine"})
        self.assertEqual(
            self.cells(columns="title (own),title"), [{"title (own)": "mine", "title": "a"}]
        )


class OrderTest(ListTest):
    def test_empty_at_the_end_in_both_directions(self):
        for title, due in (("a", day(9)), ("b", ""), ("c", day(3)), ("d", ""), ("e", day(9))):
            self.new_task(title=title, due=due)
        self.assertEqual(self.letters(sort_1="due"), "caebd")
        self.assertEqual(self.letters(sort_1="due", down_1="on"), "aecbd")
        self.assertEqual(self.letters(sort_1="due", sort_2="title", down_2="on"), "ceadb")
        self.assertEqual(self.letters(sort_2="title", down_2="on"), "edcba")

    def test_by_meaning(self):
        for title, priority in (("a", "normal"), ("b", "urgent"), ("c", "low"), ("d", "high")):
            self.new_task(title=title, priority=priority)
        self.assertEqual(self.letters(sort_1="priority"), "cadb")
        self.assertEqual(self.letters(sort_1="priority", down_1="on"), "bdac")
        a, b, c, d = Task.objects.all()
        self.change(a, status="waiting")
        self.change(b, status="in progress")
        self.assertEqual(self.letters(sort_1="status"), "cdba")
        self.admin.post(f"/statuses/{Status.WAITING}/up")
        self.admin.post(f"/statuses/{Status.WAITING}/up")
        self.assertEqual(self.letters(sort_1="status"), "acdb")

    def test_numbers_names_and_own_fields(self):
        size, paid = self.field("Size", "number"), self.field("Paid", "yes/no")
        for title, number, estimate in (
            ("b", "10", "9"),
            ("Ä", "9", "10"),
            ("C", "-1", ""),
            ("a", "", ""),
        ):
            self.new_task(
                title=title,
                estimate=estimate,
                **{size.key: number, paid.key: "yes" if number == "9" else "no"},
            )
        self.assertEqual(self.letters(sort_1="title"), "aÄbC")
        self.assertEqual(self.letters(sort_1="Size"), "CÄba")
        self.assertEqual(self.letters(sort_1="estimate"), "bÄCa")
        self.assertEqual(self.letters(sort_1="Paid", down_1="on"), "ÄbCa")


class FilterTest(ListTest):
    def test_words(self):
        self.join(self.hall, "boss", "manager")
        wim, boss = self.user("wim").pk, self.user("boss").pk
        a = self.new_task(title="a", assignee=wim, type="Defect")
        self.new_task(title="b", assignee=boss, priority="high")
        c = self.new_task(title="c")
        self.change(c, status="done")
        for field, comparison, value, expected in (
            ("assignee", "is", "me", "a"), ("assignee", "is", "Boss", "b"),
            ("assignee", "is not", "me", "bc"), ("assignee", "contains", "O", "b"),
            ("assignee", "is empty", "", "c"), ("assignee", "is not empty", "", "ab"),
            ("title", "is", "A", "a"), ("title", "contains", "", "abc"),
            ("type", "is", "defect", "a"), ("status", "is", "done", "c"),
            ("status", "is not", "new", "c"), ("status", "is", "nonsense", ""),
            ("priority", "is", "high", "b"), ("project", "is", "hall", "abc"),
            ("project", "contains", "town", "abc"), ("number", "is", a.pk, "a"),
            ("nonsense", "is", "x", "abc"), ("title", "nonsense", "b", "b"),
        ):  # fmt: skip
            self.assertEqual(
                self.where(field, comparison, value), expected, (field, comparison, value)
            )
        self.assertEqual(self.where("assignee", "is", "me", self.boss), "b")

    def test_days(self):
        today = timezone.localdate()
        for title, days in (("a", -3), ("b", -2), ("c", 0), ("d", 2), ("e", 3), ("f", None)):
            self.new_task(title=title, due="" if days is None else today + timedelta(days=days))
        for comparison, value, expected in (
            ("before", today, "ab"), ("after", today, "de"), ("is", today, "c"),
            ("in the next days", "3", "cd"), ("in the next days", "4", "cde"),
            ("in the next days", "1", "c"), ("more than days ago", "2", "a"),
            ("more than days ago", "0", "ab"), ("is empty", "", "f"),
            ("is not", today, "abdef"),
        ):  # fmt: skip
            self.assertEqual(self.where("due", comparison, value), expected, (comparison, value))

    def test_numbers(self):
        for title, estimate in (("a", "2.5"), ("b", "10"), ("c", "")):
            self.new_task(title=title, estimate=estimate)
        self.assertEqual(self.where("estimate", "at least", "2,5"), "ab")
        self.assertEqual(self.where("estimate", "at most", "9"), "a")
        self.assertEqual(self.where("estimate", "is", "10.0"), "b")
        self.assertEqual(self.where("percent", "at most", "0"), "abc")

    def test_what_makes_no_sense_is_explained_and_finds_nothing(self):
        self.new_task(title="a", due=day(1))
        for field, comparison, value, reason in (
            ("due", "before", "soon", "enter a day"), ("estimate", "at least", "x", "enter a number"),
            ("due", "in the next days", "-1", "whole number"), ("title", "before", day(1), "only for days"),
            ("due", "at least", "1", "only for numbers"), ("due", "after", "9999-12-31", "calendar"),
            ("due", "in the next days", "999999", None), ("due", "more than days ago", "999999", "calendar"),
        ):  # fmt: skip
            answer = self.get(field_1=field, is_1=comparison, value_1=value)
            self.assertIn(reason or "", self.error(answer) or "", (field, comparison, value))
            if reason:
                self.assertNotContains(answer, "task-row")

    def test_several_and_together_with_those_from_before(self):
        size = self.field("Size", "number", in_list="on")
        until = self.field("Until", "date")
        for title, number in (("a", "1"), ("b", "5"), ("c", "9")):
            self.new_task(title=title, **{size.key: number, until.key: day(int(number))})
        query = {"field_1": "Size", "is_1": "at least", "value_1": "5",
                 "field_2": "title", "is_2": "is not", "value_2": "c"}  # fmt: skip
        self.assertEqual(self.letters(**query), "b")
        self.assertEqual(self.letters(**query, field_3="Until", is_3="after", value_3=day(5)), "")
        self.assertEqual(self.letters(**query, filter_field="Size", filter_value="1"), "")
        self.assertEqual(self.letters(field_3="Until", is_3="before", value_3=day(5)), "a")

    def test_filter_for_the_status_replaces_open(self):
        done, _ = self.new_task(title="a"), self.new_task(title="b")
        self.change(done, status="done")
        query = {"field_1": "status", "is_1": "is", "value_1": "done"}
        self.assertEqual(self.letters(), "b")
        self.assertEqual(self.letters(**query), "a")
        self.assertEqual(self.letters(status="open", **query), "a")
        self.assertEqual(self.letters(status="new", **query), "")
        self.assertEqual(self.letters(**query | {"value_1": ""}), "b")  # not set yet


class GroupTest(ListTest):
    def test_names_counts_and_sums(self):
        wim = self.user("wim").pk
        self.new_task(title="a", estimate="2.5", priority="low")
        self.new_task(title="b", estimate="3", priority="urgent", assignee=wim)
        self.new_task(title="c", priority="low", assignee=wim)
        self.assertEqual(
            self.groups(group="priority"),
            ([("low", "2", "2.5"), ("urgent", "1", "3")], ("3", "5.5")),
        )
        self.assertEqual(self.letters(group="priority", sort_1="title", down_1="on"), "cab")
        self.assertEqual(self.letters(group="priority", sort_1="priority", down_1="on"), "bac")
        self.assertEqual(
            self.groups(group="assignee")[0], [("wim", "2", "3"), ("— nobody —", "1", "2.5")]
        )
        self.assertEqual(self.groups(group="type")[0], [("Task", "3", "5.5")])
        self.assertEqual(self.groups(), ([], ("3", "5.5")))
        self.assertEqual(self.groups(search="nothing", group="status"), ([], ("0", "0")))

    def test_two_people_with_the_same_name(self):
        other = Client()
        other.post("/signup", {"name": "wim", "email": "b@example.org", "password": "long enough"})
        people = type(self.user("admin")).objects.filter(name="wim").order_by("pk")
        for i, title in enumerate("abc"):
            self.join_person(people[i % 2])
            self.new_task(title=title, client=self.admin, assignee=people[i % 2].pk)
        self.assertEqual(
            [name for name, *_ in self.groups(self.admin, group="assignee")[0]],
            ["wim (wim@example.org)", "wim (b@example.org)"],
        )

    def join_person(self, person):
        self.hall.memberships.update_or_create(user=person, defaults={"role": "worker"})

    def test_every_hour_once(self):
        top = self.new_task(title="t")
        middle = self.new_task(title="m", parent=top.pk)
        self.new_task(title="x", parent=middle.pk, estimate="4", priority="high")
        done = self.new_task(title="y", parent=top.pk, estimate="6")
        self.assertEqual(self.sums(top)[3], 10)
        self.assertEqual(self.groups()[1], ("4", "10"))
        # The groups add up to the total, also when parent and subtask are in different ones.
        self.assertEqual(
            self.groups(group="priority"), ([("normal", "3", "6"), ("high", "1", "4")], ("4", "10"))
        )
        self.change(done, status="done")
        self.assertEqual(self.groups()[1], ("3", "4"))
        # Only the top one is in the list: then its hours count.
        self.assertEqual(self.groups(search="t")[1], ("1", "10"))
        # The one in between isn't in the list.
        query = {"field_1": "title", "is_1": "is not", "value_1": "m"}
        self.assertEqual(self.groups(**query)[1], ("2", "4"))

    def test_pages(self):
        wim = self.user("wim")
        for i in range(120):
            Task.objects.create(
                title=f"{i:03}", project=self.hall, type=self.type("Task"), created_by=wim,
                estimate=1, priority="low" if i < 60 else "high",
            ).stays.create(status_id=1, begin=timezone.now())  # fmt: skip
        titles = lambda **query: self.titles(self.wim, f"{LIST}?{urlencode(query)}")
        self.assertEqual(titles(), [f"{i:03}" for i in range(50)])
        self.assertEqual(titles(page=3, status="open"), [f"{i:03}" for i in range(100, 120)])
        self.assertEqual(titles(page=99), titles(page=3))
        self.assertEqual(titles(page="x"), titles())
        page = self.get(sort_1="number", down_1="on")
        following = unescape(
            re.search(r'data-testid="next-page" href="([^"]*)"', page.content.decode())[1]
        )
        self.assertEqual(self.titles(self.wim, following)[0], "069")
        self.assertNotContains(self.get(page=3), "next-page")
        for number in (1, 2, 3):
            self.assertEqual(
                self.groups(group="priority", page=number),
                ([("low", "60", "60"), ("high", "60", "60")], ("120", "120")),
            )
        self.assertEqual(len(self.file()), 121)


class FileTest(ListTest):
    def test_columns_filter_and_order_of_the_view(self):
        own = self.field("Supplier")
        self.new_task(title="b", due=day(2), estimate="2.50", **{own.key: 'Oak, "Ltd"'})
        self.new_task(title="a", due=day(1), **{own.key: "Zürn"})
        self.new_task(title="c", type="Defect")
        self.assertEqual(
            self.file(columns="title,due,estimate,Supplier", type="Task", sort_1="title"),
            [["title", "due", "estimate", "Supplier"], ["a", day(1), "", "Zürn"],
             ["b", day(2), "2.5", 'Oak, "Ltd"']],
        )  # fmt: skip
        link = re.search(
            r'data-testid="csv" href="([^"]*)"',
            self.get(columns="due", sort_1="due").content.decode(),
        )
        answer = self.wim.get(unescape(link[1]))
        self.assertEqual(
            answer.content.decode("utf-8-sig").split("\r\n")[:3], ["due", day(1), day(2)]
        )
        self.assertEqual(
            self.file()[0][:5], ["number", "title", "type", "status", "days in status"]
        )

    def test_no_formulas(self):
        own, number = self.field("=Own"), self.field("Size", "number")
        for title in ("=1+1", "+1", "-1", "@SUM(1)", "  =1", "＝1", "1=1"):
            self.new_task(title=title, **{own.key: "=2", number.key: "-5"})
        rows = self.file(columns="title,=Own,Size")
        self.assertEqual(rows[0], ["title", "'=Own", "Size"])
        self.assertEqual(
            [row[0] for row in rows[1:]], ["'=1+1", "'+1", "'-1", "'@SUM(1)", "'=1", "'＝1", "1=1"]
        )
        self.assertEqual({tuple(row[1:]) for row in rows[1:]}, {("'=2", "-5")})


class SecretTest(ListTest):
    """What is only for managers can't be found out in any way."""

    def setUp(self):
        super().setUp()
        self.secret = self.field("Cost", "number", managers_only="on", in_list="on")
        for title, cost in (("a", "300"), ("b", "100"), ("c", "200")):
            task = self.new_task(title=title)
            self.change(task, self.boss, **{self.secret.key: cost})

    def test_for_workers_it_does_not_exist(self):
        token = f"own:{self.secret.pk}"
        for name in ("Cost", "cost", token):
            queries = [
                {"columns": f"title,{name}"}, {"sort_1": name}, {"sort_2": name, "down_2": "on"},
                {"field_1": name, "is_1": "at least", "value_1": "200"},
                {"field_2": name, "is_2": "is empty"}, {"filter_field": name, "filter_value": "200"},
            ]  # fmt: skip
            for query in queries:
                for client in (self.wim, self.rita, self.guest):
                    answer = self.get(client, **query)
                    self.assertNotContains(answer, "Cost")
                    # The random secret against forged forms can have a 200 in it by chance.
                    page = re.sub(r"\b[A-Za-z0-9]{64}\b", "", answer.content.decode())
                    self.assertNotIn("200", page)
                    self.assertEqual(self.letters(client, **query), "abc", query)
                    self.assertNotIn("200", str(self.file(client, **query)))
                    self.assertNotIn("Cost", str(self.file(client, **query)))
        self.assertEqual(self.letters(self.boss, sort_1="Cost"), "bca")
        self.assertEqual(self.file(self.boss, columns="Cost")[1:], [["300"], ["100"], ["200"]])

    def test_shared_view(self):
        self.store("Dear", more={"shared": "on"}, columns="title,Cost", sort_1="Cost",
                   field_1="Cost", is_1="at least", value_1="200")  # fmt: skip
        for client, letters in ((self.boss, "ca"), (self.wim, "abc")):
            link = unescape(
                re.search(r'href="([^"]*)" data-testid="show"', self.get(client).content.decode())[
                    1
                ]
            )
            self.assertEqual("".join(self.titles(client, link)), letters)
            page = client.get(link).content.decode()
            self.assertEqual("Cost" in page or "200" in page, client == self.boss)

    def test_manager_only_in_one_of_the_projects(self):
        self.join(self.roof, "boss", "reader")
        roof = self.new_task("ROOF", title="r")
        self.change(roof, self.admin, **{self.secret.key: "250"})
        query = {"columns": "title,Cost", "sort_1": "Cost", "status": "all"}
        self.assertEqual(self.letters(self.boss, "/tasks", **query), "bcar")
        self.assertEqual(self.letters(self.admin, "/tasks", **query), "bcra")
        self.assertNotIn("250", str(self.file(self.boss, "/tasks", **query)))
        query |= {"field_1": "Cost", "is_1": "at least", "value_1": "1"}
        self.assertEqual(self.letters(self.boss, "/tasks", **query), "bca")


class ViewTest(ListTest):
    def names(self, client=None, base=LIST):
        page = (client or self.wim).get(base).content.decode()
        return [
            (
                unescape(re.search('data-testid="show"[^>]*>([^<]*)<', row)[1]),
                'data-testid="delete"' in row,
            )
            for row in re.findall(r'data-testid="view-row">.*?</span>\n', page, re.DOTALL)
        ]

    def test_own_and_shared(self):
        self.new_task(title="b")
        self.new_task(title="a")
        self.store("Mine", self.wim, sort_1="title")
        self.assertEqual(self.names(), [("Mine", True)])
        self.assertEqual(self.names(self.boss), [])
        self.store("Mine", self.wim, more={"shared": "on"}, expected=403)
        self.store("All", more={"shared": "on"}, columns="title", sort_1="title")
        self.assertEqual(self.names(), [("All", False), ("Mine", True)])
        self.assertEqual(self.names(self.admin), [("All", True)])
        self.assertEqual(self.names(self.wim, "/p/ROOF/tasks"), [])
        self.assertEqual(self.names(self.wim, "/tasks"), [])
        self.store(" ", self.wim, expected=422)

    def test_same_name_replaces(self):
        self.store("X", sort_1="title")
        self.store("x", sort_1="due")
        self.assertEqual(SavedView.objects.get().entries["sort_1"], "due")
        self.store("X", more={"shared": "on"})
        self.assertTrue(SavedView.objects.get().shared)
        self.store("X", self.wim, sort_1="number")  # a worker can't replace that one
        self.assertEqual(SavedView.objects.count(), 2)
        self.store("X", self.admin, more={"shared": "on"}, sort_1="start")
        view = SavedView.objects.get(shared=True)
        self.assertEqual((view.owner.name, view.entries["sort_1"]), ("boss", "start"))

    def test_delete(self):
        self.store("Mine", self.wim)
        self.store("All", more={"shared": "on"})
        mine, shared = (SavedView.objects.get(name=name).pk for name in ("Mine", "All"))
        self.assertEqual(self.boss.post(f"/views/{mine}/delete").status_code, 404)
        self.assertEqual(self.wim.post(f"/views/{shared}/delete").status_code, 403)
        self.assertRedirects(self.wim.post(f"/views/{mine}/delete"), LIST)
        self.assertRedirects(self.admin.post(f"/views/{shared}/delete"), LIST)
        self.assertFalse(SavedView.objects.exists())

    def test_first_view(self):
        self.new_task(title="b")
        self.new_task(title="a")
        self.store("A", more={"first_view": "on"}, expected=422)
        self.store("A", more={"shared": "on", "first_view": "on"}, sort_1="title")
        self.assertEqual(self.letters(), "ab")
        self.assertEqual("".join(self.titles(self.wim, LIST)), "ab")
        self.assertEqual(self.letters(status="open"), "ba")
        self.assertEqual(self.file()[1][1], "a")
        self.store("B", more={"shared": "on", "first_view": "on"}, sort_1="number")
        self.assertEqual(SavedView.objects.get(first=True).name, "B")
        self.assertEqual("".join(self.titles(self.wim, LIST)), "ba")

    def test_everything_is_kept_and_survives_new_names(self):
        own = self.field("Size, in m", "number")
        self.new_task(title="a", **{own.key: "3"}, assignee=self.user("wim").pk)
        self.new_task(title="b", **{own.key: "4"})
        query = {"columns": "Size, in m,title", "sort_1": "Size, in m", "down_1": "on",
                 "group": "assignee", "field_1": "Size, in m", "is_1": "at least", "value_1": "3",
                 "field_2": "status", "is_2": "is", "value_2": "new", "status": "all"}  # fmt: skip
        self.store("V", more={"shared": "on"}, **query)
        own.name = "Length"
        own.save()
        address = f"{LIST}?view={SavedView.objects.get().pk}"
        page = self.wim.get(address)
        self.assertEqual([c.name for c in page.context["columns"]], ["Length", "title"])
        self.assertEqual("".join(self.titles(self.wim, address)), "ab")
        self.assertContains(page, "group-row", 2)

    def test_address_for_a_colleague(self):
        self.new_task(title="a", assignee=self.user("wim").pk)
        self.new_task(title="b")
        self.store("Mine", self.wim, field_1="assignee", is_1="is", value_1="me")
        link = unescape(
            re.search(r'href="([^"]*)" data-testid="show"', self.get().content.decode())[1]
        )
        self.assertEqual(self.titles(self.wim, link), ["a"])
        self.assertEqual(self.titles(self.boss, link), [])
        self.assertContains(self.boss.get(link), 'value="me"')
        self.assertEqual(self.names(self.boss, link), [])


class AllProjectsTest(ListTest):
    def test_only_what_the_person_sees(self):
        self.new_task(title="h")
        self.new_task("ROOF", title="r")
        self.assertEqual(self.letters(base="/tasks"), "hr")
        self.assertEqual(self.letters(self.guest, "/tasks"), "h")
        self.assertNotContains(self.guest.get("/tasks"), "ROOF")
        self.assertEqual([c["project"] for c in self.cells(base="/tasks")], ["HALL", "ROOF"])
        self.assertEqual(
            self.letters(base="/tasks", field_1="project", is_1="is", value_1="ROOF"), "r"
        )
        self.assertEqual(len(self.file(self.guest, "/tasks")), 2)
        self.assertEqual(Client().get("/tasks").status_code, 302)
        self.assertEqual(Client().get("/tasks.csv").status_code, 302)
        self.assertEqual(self.guest.get("/p/ROOF/tasks.csv").status_code, 404)

    def test_views(self):
        self.store("Mine", self.wim, "/tasks", columns="title")
        self.store("All", self.boss, "/tasks", more={"shared": "on"}, expected=403)
        self.store(
            "All", self.admin, "/tasks", more={"shared": "on", "first_view": "on"}, columns="due"
        )
        self.assertEqual(SavedView.objects.filter(project=None).count(), 2)
        self.assertEqual([c.name for c in self.guest.get("/tasks").context["columns"]], ["due"])


class ChangePickedTest(ListTest):
    def test_all_fields(self):
        a, b, c = (self.new_task(title=t, start=day(1), due=day(2)) for t in "abc")
        wim = self.user("wim")
        changes = {
            "set_status": "waiting",
            "set_assignee": wim.pk,
            "set_priority": "high",
            "set_due": day(9),
        }
        self.assertEqual(self.pick([a, b], **changes), {})
        a, b, c = self.fresh(a, b, c)
        for task in (a, b):
            self.assertEqual(
                (str(task.status), task.assignee, task.priority), ("waiting", wim, "high")
            )
            self.assertEqual(self.days(task), (1, 9))
            self.assertEqual(task.changes.count(), 4)
        self.assertEqual((c.version, self.days(c)), (1, (1, 2)))
        self.assertEqual(self.pick([a, b], set_assignee="nobody", move_days="-1"), {})
        self.assertEqual((self.fresh(a).assignee, self.days(a)), (None, (0, 8)))

    def test_refused_as_a_whole(self):
        a = self.new_task(title="a", due=day(1))
        for entries, reason in (
            ({}, "Choose first"), ({"move_days": "x"}, "whole number"), ({"set_due": "x"}, "enter a day"),
            ({"set_due": day(3), "move_days": "1"}, "either"), ({"set_status": "x"}, "from the list"),
        ):  # fmt: skip
            answer = self.wim.post(
                f"{LIST}/change", {"pick": a.pk, "query": "columns=title"} | entries
            )
            self.refuse(answer, reason)
            self.assertContains(answer, "checked", status_code=422)
        self.refuse(self.wim.post(f"{LIST}/change", {"set_due": day(1)}), "Tick the tasks")
        self.assertEqual(self.fresh(a).version, 1)

    def test_the_others_are_changed_all_the_same(self):
        a, b, c = (self.new_task(title=t, start=day(5)) for t in "abc")
        none = self.new_task(title="none")
        roof = self.new_task("ROOF", title="roof", client=self.admin)
        self.join(self.roof, "wim", "reader")
        hidden = self.new_task("ROOF", title="hidden", client=self.admin)
        failed = self.pick([a, b, c, roof], base="/tasks", set_due=day(5))
        self.assertEqual(list(failed), ["roof"])
        self.assertIn("Only managers and workers", failed["roof"])
        self.assertIn("3 tasks changed", self.after)
        self.change(b, start=day(8), due=day(9))
        failed = self.pick(self.fresh(a, b), set_due=day(6))
        self.assertEqual(list(failed), ["b"])
        self.assertIn("before the first day", failed["b"])
        self.assertIn("neither", self.pick([none], move_days="1")["none"])
        failed = self.pick([hidden], self.guest, set_priority="low")
        self.assertEqual(list(failed), [f"Task {hidden.pk}"])
        # The list of those that failed is there once.
        self.assertNotIn("failed-row", self.wim.get("/tasks").content.decode())

    def test_rules_of_a_single_task(self):
        field = self.field("Supplier", required="on", for_types=["Purchase"])
        a = self.new_task(title="a", type="Purchase", **{field.key: "Oak"})
        b = self.new_task(title="b", type="Purchase", client=self.admin, **{field.key: "x"})
        b.values.all().delete()
        self.assertEqual(
            self.pick([a, b], set_priority="low"), {"b": "Supplier: this has to be filled in."}
        )
        rita = self.user("rita").pk
        self.refuse(
            self.wim.post(f"{LIST}/change", {"pick": a.pk, "set_assignee": rita}), "from the list"
        )
        for new, more in (("in progress", {"need_comment": "on"}), ("waiting", {})):
            entries = {"type": "Purchase", "old": "new", "new": new, "role": "worker"}
            self.assertRedirects(self.admin.post("/steps", entries | more), "/steps")
        self.assertIn("can't go", self.pick([a], set_status="done")["a"])
        self.assertIn("needs a comment", self.pick([a], set_status="in progress")["a"])
        self.assertEqual(self.pick([a], set_status="waiting"), {})
        fixed = {"fixed_type": "Purchase", "fixed_status": "waiting", "fixed_field": "due"}
        self.assertRedirects(self.admin.post("/steps/fixed", fixed), "/steps")
        self.assertIn("can't be changed", self.pick([self.fresh(a)], set_due=day(1))["a"])
        page = self.get().content.decode()
        self.assertEqual(page.count("quick-due"), 1)  # only in the other task
        self.assertEqual(page.count("quick-assignee"), 2)

    def test_parent_and_subtasks_together(self):
        top = self.new_task(title="top")
        sub = self.new_task(title="sub", parent=top.pk, start=day(1), due=day(2))
        blocked, blocker = self.new_task(title="blocked"), self.new_task(title="blocker")
        self.linked(blocked, "blocked by", blocker)
        top = self.fresh(top)
        self.assertIn("calculated", self.pick([top], move_days="2")["top"])
        later = self.new_task(title="later", parent=top.pk, start=day(5), due=day(8))
        for days, expected in ((2, (3, 10)), (-2, (1, 8))):  # it moves with all its subtasks
            self.assertEqual(self.pick(self.fresh(top, sub, later), move_days=days), {})
            self.assertEqual(self.days(top), expected)
        self.assertIn("calculated", self.pick(self.fresh(top, sub), move_days="2")["top"])
        self.pick([later], set_status="cancelled")
        self.assertIn("Subtasks still open", self.pick([top], set_status="done")["top"])
        self.assertEqual(self.pick(self.fresh(top, sub, blocked, blocker), set_status="done"), {})
        self.assertEqual(
            {t.status_id for t in self.fresh(top, sub, blocked, blocker)}, {Status.DONE}
        )

    def test_moving_a_chain(self):
        a, b, c, d = (
            self.new_task(title=t, start=day(i), due=day(i))
            for i, t in ((3, "a"), (4, "b"), (6, "c"), (7, "d"))
        )
        for first, second in ((a, b), (b, c), (c, d)):
            self.linked(second, "follows", first)
        now = lambda: [self.days(t)[0] for t in (a, b, c, d)]
        for days, expected in ((3, [6, 7, 9, 10]), (-5, [1, 2, 4, 5])):
            for order in ((a, b, c, d), (d, b, c, a)):
                before = now()
                self.assertEqual(self.pick(self.fresh(*order), move_days=str(days)), {})
                self.assertEqual(now(), [n + days for n in before])
        # Only the first one: the others follow as far as they have to.
        at = now()
        self.assertEqual(self.pick([self.fresh(a)], move_days="2"), {})
        self.assertEqual(now(), [at[0] + 2, at[1] + 2, at[2] + 1, at[3] + 1])
        self.assertIn("Moved, because of what they follow", self.after)
        self.assertIn("too early", self.pick([self.fresh(b)], move_days="-1")["b"])

    def test_changed_meanwhile(self):
        a, b = self.new_task(title="a", due=day(1)), self.new_task(title="b", due=day(1))
        self.change(a, self.boss, due=day(9))
        self.change(b, self.boss, title="b2")
        failed = self.pick([a, b], set_due=day(4))  # with the versions from before
        self.assertEqual(list(failed), ["a"])
        self.assertIn("boss has changed this", failed["a"])
        self.assertEqual((self.days(a)[1], self.days(b)[1]), (9, 4))

    def test_who_can_pick(self):
        self.new_task(title="a")
        for client, count in ((self.rita, 0), (self.guest, 0), (self.wim, 1)):
            page = self.get(client).content.decode()
            for testid in ("pick", "quick-due", "quick-assignee", "change-picked"):
                self.assertEqual(page.count(f'data-testid="{testid}"'), count, testid)


class QuickTest(ListTest):
    def test_person_and_last_day(self):
        task = self.new_task(title="a", start=day(5))
        wim = self.user("wim")
        self.assertEqual(self.quick(task, assignee=wim.pk).status_code, 204)
        self.assertEqual(self.quick(task, due=day(7)).status_code, 204)  # one's own older version
        self.assertEqual((self.fresh(task).assignee, self.days(task)), (wim, (5, 7)))
        self.assertEqual(self.quick(task, due="", assignee="").status_code, 204)
        self.assertEqual((self.fresh(task).assignee, self.days(task)), (None, (5, None)))
        for entries, reason in (
            ({"due": day(4)}, "before the first day"), ({"due": "x"}, "enter a day"),
            ({"assignee": self.user("rita").pk}, "manager or worker"),
        ):  # fmt: skip
            answer = self.quick(task, **entries)
            self.assertEqual(answer.status_code, 422)
            self.assertIn(reason, answer.content.decode())
        self.assertEqual(self.quick(task, self.rita, due=day(9)).status_code, 403)
        self.assertEqual(self.quick(task, title="x").status_code, 204)
        self.assertEqual(self.fresh(task).title, "a")

    def test_not_over_what_somebody_else_did(self):
        task = self.new_task(title="a", due=day(5))
        self.change(task, self.boss, due=day(8))
        self.assertIn("boss has changed this", self.quick(task, due=day(6)).content.decode())
        self.assertEqual(self.quick(task, assignee=self.user("wim").pk).status_code, 204)
        self.assertEqual(self.days(task)[1], 8)

    def test_only_where_it_is_possible(self):
        top = self.new_task(title="top")
        self.new_task(title="sub", parent=top.pk, due=day(3))
        page = self.get().content.decode()
        self.assertEqual(page.count('data-testid="quick-due"'), 1)
        self.assertEqual(page.count('data-testid="quick-assignee"'), 2)
        self.assertIn("calculated", self.quick(top, due=day(9)).content.decode())
        self.assertEqual(Project.objects.count(), 2)
