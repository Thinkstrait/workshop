"""Types and fields that the administrator makes. Run: ./test.sh"""

import re
from html import unescape

from custom.models import Entry, Field, TaskType, read_number
from projects.models import Project
from tasks.models import Task

from .test_rules import TASK
from .test_structure import StructureTest


class CustomTest(StructureTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "rita", "reader")
        self.boss = self.sign_up("boss")
        self.join(self.hall, "boss", "manager")

    def type(self, name):
        return TaskType.objects.get(name=name)

    def field(self, name, kind="text", for_types=(), **entries):
        entries["for_types"] = [self.type(t).pk for t in for_types]
        answer = self.admin.post("/fields", {"name": name, "kind": kind} | entries)
        self.assertRedirects(answer, "/fields", msg_prefix=self.error(answer) or "")
        return Field.objects.get(name=name)

    def values(self, task, client=None):
        """{name of the field: value} as on the page, for the type that the task has."""
        page = (client or self.boss).get(f"/t/{task.pk}").content.decode()
        page = re.sub("<template.*?</template>", "", page, flags=re.DOTALL)
        found = {}
        for tag in re.finditer(r'<(\w+)[^>]*data-testid="field"[^>]*>', page):
            name = unescape(re.search('data-field="([^"]*)"', tag[0])[1])
            if tag[1] == "input" and "checkbox" in tag[0]:
                found[name] = "checked" in tag[0]
            elif tag[1] == "input":
                value = re.search(' value="([^"]*)"', tag[0])
                found[name] = unescape(value[1]) if value else ""
            else:
                rest = page[tag.end() :].split(f"</{tag[1]}>")[0]
                if tag[1] == "select":
                    chosen = re.search(r'value="([^"]*)" selected', rest)
                    rest = chosen[1] if chosen else ""
                found[name] = unescape(rest)
        return found

    def columns(self, query="", client=None, project="HALL"):
        page = (client or self.wim).get(f"/p/{project}/tasks{query}").content.decode()
        rows = page.split('data-testid="task-row"')[1:]
        cell = r'data-testid="value" data-field="([^"]*)">([^<]*)<'
        return [{unescape(a): unescape(b) for a, b in re.findall(cell, row)} for row in rows]


class TypeTest(CustomTest):
    def test_administrator_only(self):
        field = self.field("A")
        for address in ("/types", "/fields", f"/fields/{field.pk}", "/types/1"):
            self.assertRefused(self.boss.get(address), "administrator", 403)
            self.assertRefused(self.boss.post(address, {"name": "x"}), "administrator", 403)
        self.assertRefused(self.boss.post("/types/2/up"), "administrator", 403)

    def test_add_rename_order_text(self):
        text = "Where:\r\nSince when:"
        self.assertRedirects(self.admin.post("/types", {"name": "Visit", "text": text}), "/types")
        self.assertRefused(self.admin.post("/types", {"name": "vISIT"}), "already", 422)
        self.assertRefused(self.admin.post("/types", {"name": " "}), "name", 422)
        visit = self.type("Visit")
        for _ in range(5):
            self.admin.post(f"/types/{visit.pk}/up")
        self.assertEqual([t.name for t in TaskType.objects.all()][:2], ["Visit", "Task"])
        page = self.wim.get("/p/HALL/new-task")
        self.assertContains(page, "Where:\nSince when:</textarea>")
        task = self.new_task(type="Visit")
        self.admin.post(f"/types/{visit.pk}", {"name": "Inspection", "text": ""})
        self.assertEqual(self.on_page(f"/t/{task.pk}", "type", self.rita), ["Inspection"])
        self.assertEqual(
            self.titles(self.wim, "/p/HALL/tasks?status=all&type=Inspection"), [task.title]
        )
        # A page that was opened before still has the old name.
        self.change(task, type="Visit", title="Other")
        self.assertEqual([c.field for c in task.changes.all()], ["title"])

    def settings(self, *names, **more):
        page = self.boss.get("/p/HALL/settings").content.decode()
        shown = re.search(r'name="types_shown" value="([^"]*)"', page)[1]
        entries = {"name": "Town hall", "public": "on", "types_shown": shown}
        entries["version"] = Project.objects.get(key="HALL").version
        entries["use_type"] = [self.type(name).pk for name in names]
        return self.boss.post("/p/HALL/settings", entries | more)

    def test_types_of_a_project(self):
        defect = self.new_task(type="Defect")
        self.refuse(self.settings(), "at least one type")
        self.assertRedirects(self.settings("Task", "Purchase"), "/p/HALL")
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"type": "Defect"}), "Type")
        self.assertNotContains(self.wim.get("/p/HALL/new-task"), ">Defect<")
        self.change(defect, title="Still a defect")
        self.assertEqual(Task.objects.get().type.name, "Defect")
        self.refuse(self.wim.post(f"/t/{defect.pk}/copy"), "Defect")
        task = self.new_task()
        self.refuse(self.edit(task, type="Defect"), "Type")
        self.new_task("ROOF", type="Defect")
        # A type that the page didn't show stays as it is; a new one can be used at once.
        self.assertRedirects(self.settings("Purchase", types_shown=""), "/p/HALL")
        self.admin.post("/types", {"name": "Visit"})
        self.new_task(type="Visit")
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"type": "Defect"}), "Type")


class FieldTest(CustomTest):
    def test_rules(self):
        text = self.field("Colour", longest="5")
        number = self.field("Amount", "number", smallest="1", largest="10,5")
        date = self.field("Until", "date")
        yes = self.field("Paid", "yes/no", required="on")
        choice = self.field("Store", "choice", entries="Main store\r\n\r\nYard")
        for field, wrong, name in (
            (text, "yellow", "Colour"),
            (number, "0.5", "Amount"),
            (number, "11", "Amount"),
            (number, "x", "Amount"),
            (number, "1,234.5", "Amount"),
            (date, "14.05.2027", "Until"),
            (choice, "Attic", "Store"),
        ):
            answer = self.wim.post("/p/HALL/new-task", TASK | {field.key: wrong})
            self.refuse(answer, f"{name}: ")
            self.assertContains(answer, "Clean the gutter", status_code=422)
        self.assertFalse(Task.objects.exists())
        fits = {text.key: "green", number.key: "2,50", date.key: "2027-05-14", yes.key: "yes"}
        task = self.new_task(**fits, **{choice.key: "Yard"})
        self.assertEqual(
            self.values(task),
            {
                "Colour": "green",
                "Amount": "2.5",
                "Until": "2027-05-14",
                "Paid": True,
                "Store": "Yard",
            },
        )
        self.assertEqual(self.values(task, self.rita)["Paid"], "yes")
        self.refuse(self.edit(task, **{number.key: "99"}), "Amount: ")

    def test_refused_definitions(self):
        self.field("Amount", "number")
        for reason, entries in (
            ("name", {"name": ""}),
            ("already", {"name": "AMOUNT"}),
            ("Kind", {"kind": "x"}),
            ("ATTIC", {"for_projects": "HALL, attic"}),
            ("at least one", {"kind": "choice"}),
            ("twice", {"kind": "choice", "entries": "a\nA"}),
            ("no entry", {"kind": "choice", "entries": "a", "from_start": "b"}),
            ("less than", {"kind": "number", "smallest": "5", "largest": "4"}),
            ("Smallest", {"kind": "number", "smallest": "x"}),
            ("largest possible", {"kind": "number", "largest": "4", "from_start": "5"}),
            ("Greatest length", {"longest": "0"}),
            ("no number field “X”", {"kind": "calculated", "first": "X", "second": "Amount"}),
            ("Second", {"kind": "calculated", "first": "amount", "operation": "plus"}),
            ("Operation", {"kind": "calculated", "first": "Amount", "second": "Amount"}),
        ):
            answer = self.admin.post("/fields", {"name": "New", "kind": "text"} | entries)
            self.refuse(answer, reason)
        # What belongs to another kind doesn't matter: the page doesn't even show it.
        self.field("New", smallest="x", first="y", entries="a\na")

    def test_required_counts_only_when_a_person_saves(self):
        old = self.new_task(start="2027-05-01", due="2027-05-01", type="Purchase")
        first = self.new_task(start="2027-05-01", due="2027-05-01")
        supplier = self.field("Supplier", required="on", for_types=["Purchase"])
        self.wim.post(f"/t/{old.pk}/checks", {"check_text": "x"})
        self.wim.post(f"/t/{old.pk}/checks/{old.checklist.get().pk}", {"checked": "1"})
        self.linked(old, "follows", first)
        self.assertEqual(self.days(old), (2, 2))
        self.assertRedirects(self.wim.post(f"/t/{old.pk}/copy"), f"/t/{first.pk + 1}")
        self.refuse(self.edit(old, title="x"), "Supplier: this has to be filled in")
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {"type": "Purchase"}), "Supplier")
        self.change(old, title="x", **{supplier.key: "Oak Ltd"})
        self.new_task()  # another type
        self.refuse(self.edit(first, type="Purchase"), "Supplier")

    def test_other_type_and_back(self):
        supplier = self.field("Supplier", for_types=["Purchase"])
        place = self.field("Place", for_types=["Defect", "Task"])
        both = self.field("Colour")
        task = self.new_task(type="Purchase", **{supplier.key: "Oak Ltd", place.key: "ignored"})
        self.assertEqual(self.values(task), {"Supplier": "Oak Ltd", "Colour": ""})
        self.change(task, type="Defect", **{place.key: "Roof", both.key: "red"})
        self.assertEqual(self.values(task), {"Place": "Roof", "Colour": "red"})
        self.assertEqual(self.values(task, self.rita), {"Place": "Roof", "Colour": "red"})
        self.change(task, type="Purchase")
        self.assertEqual(self.values(task), {"Supplier": "Oak Ltd", "Colour": "red"})
        changes = [(c.label, c.old, c.new) for c in task.changes.all()][::-1]
        self.assertEqual(
            changes,
            [
                ("Type", "Purchase", "Defect"),
                ("Place", "", "Roof"),
                ("Colour", "", "red"),
                ("Type", "Defect", "Purchase"),
            ],
        )

    def test_projects(self):
        self.field("Beam", for_projects="roof", in_list="on")
        self.assertEqual(self.values(self.new_task(), self.admin), {})
        self.assertEqual(self.values(self.new_task("ROOF"), self.admin), {"Beam": ""})
        self.assertEqual(self.columns(), [{}])
        self.assertEqual(self.columns(project="ROOF"), [{"Beam": ""}])

    def test_entries(self):
        field = self.field(
            "Store", "choice", entries="Main\nYard", from_start="main", required="on"
        )
        yard, main = self.new_task(**{field.key: "Yard"}), self.new_task()
        entry = Entry.objects.get(name="Yard")
        address = f"/fields/{field.pk}/entries/{entry.pk}"
        self.refuse(self.admin.post(address, {"entry_name": "MAIN"}), "already")
        self.refuse(self.admin.post(address, {"entry_name": ""}), "name")
        self.assertEqual(self.boss.post(address, {"entry_name": "x"}).status_code, 403)
        self.assertRedirects(
            self.admin.post(address, {"entry_name": "Court"}), f"/fields/{field.pk}"
        )
        self.assertEqual(self.values(yard)["Store"], "Court")
        self.change(yard, title="x", **{field.key: "Yard"})  # from a page opened before
        self.assertContains(self.admin.get(f"/fields/{field.pk}"), f'action="{address}/remove"')
        self.assertRedirects(self.admin.post(address + "/remove"), f"/fields/{field.pk}")
        self.change(yard, title="y", **{field.key: "Court"})
        self.assertEqual(self.values(yard)["Store"], "Court")
        self.refuse(self.edit(main, **{field.key: "Court"}), "Store: choose")
        self.refuse(self.wim.post("/p/HALL/new-task", TASK | {field.key: "Court"}), "Store: ")
        last = f"/fields/{field.pk}/entries/{Entry.objects.get(name='Main').pk}/remove"
        self.refuse(self.admin.post(last), "at least one")
        same = {"name": "Store", "kind": "choice", "from_start": "Main"}
        self.admin.post(f"/fields/{field.pk}", same | {"entries": "Main\ncourt\nAttic"})
        self.assertEqual(
            [(e.name, e.active) for e in field.entries.all()],
            [("Main", True), ("Court", True), ("Attic", True)],
        )
        self.admin.post(last)
        self.assertEqual(self.values(main)["Store"], "Main")
        self.assertEqual(self.values(self.new_task())["Store"], "")  # nothing from the start now

    def test_from_the_start(self):
        old = self.new_task()
        field = self.field("Deliver to", from_start="Main store", for_types=["Task", "Purchase"])
        self.assertEqual(self.values(old), {"Deliver to": ""})
        self.assertContains(self.wim.get("/p/HALL/new-task"), 'value="Main store"')
        cleared = self.new_task(**{field.key: ""})
        self.assertEqual(self.values(cleared), {"Deliver to": ""})
        self.change(cleared, type="Defect")
        self.change(cleared, type="Purchase")
        self.assertEqual(self.values(cleared), {"Deliver to": ""})

    def test_calculated(self):
        amount = self.field("Amount", "number", for_types=["Purchase"])
        price = self.field("Price", "number")
        for operation in ("plus", "minus", "times"):
            self.field(
                operation,
                "calculated",
                first="Amount",
                operation=operation,
                second="Price",
                in_list="on",
            )
        task = self.new_task(type="Purchase", **{amount.key: "3", price.key: "0,335"})
        names = ("plus", "minus", "times")
        results = lambda: tuple(self.values(task, self.rita)[name] for name in names)
        self.assertEqual(results(), ("3.34", "2.67", "1.01"))
        self.assertEqual(self.columns(), [dict(zip(names, results(), strict=True))])
        self.change(task, **{price.key: "-0.001"})
        self.assertEqual(results(), ("3.00", "3.00", "0.00"))
        self.assertEqual(len(self.columns("?filter_field=times&filter_value=0")), 1)
        self.change(task, **{price.key: ""})
        self.assertEqual(results(), ("", "", ""))
        self.change(task, type="Task", **{price.key: "5"})  # has no amount
        self.assertEqual(results(), ("", "", ""))

    def test_kind_of_a_used_field(self):
        field = self.field("Amount", "number")
        change = lambda: self.admin.post(f"/fields/{field.pk}", {"name": "Amount", "kind": "text"})
        self.field("Twice", "calculated", first="Amount", operation="plus", second="Amount")
        self.refuse(change(), "calculated")
        Field.objects.get(name="Twice").delete()
        self.new_task(**{field.key: "3"})
        self.refuse(change(), "tasks with a value")

    def test_numbers(self):
        for text, raw in (
            ("007", "7"),
            ("-0", "0"),
            ("1,50", "1.5"),
            (".5", "0.5"),
            ("5.", "5"),
            ("+3", "3"),
            ("", None),
            (".", None),
            ("1e5", None),
            ("٣", None),
            ("0.1234567", None),
            ("1234567890123", None),
            ("123456789012.123456", "123456789012.123456"),
        ):
            self.assertEqual(read_number(text), raw, text)


class ManagersOnlyTest(CustomTest):
    def test_nobody_else_sees_it_anywhere(self):
        secret = self.field(
            "Opinion", managers_only="on", in_list="on", required="on", from_start="Silent"
        )
        cost = self.field("Cost", "number", managers_only="on")
        self.field(
            "Bill", "calculated", first="Cost", operation="plus", second="Cost", in_list="on"
        )
        task = self.new_task(**{secret.key: "by a worker"})  # nor is it demanded from them
        self.assertEqual(self.values(task), {"Opinion": "Silent", "Cost": "", "Bill": ""})
        self.change(task, self.boss, **{secret.key: "Expensive", cost.key: "21"})
        self.assertEqual(
            self.columns(client=self.boss), [{"Opinion": "Expensive", "Bill": "42.00"}]
        )
        self.assertIn("Opinion", "".join(self.on_page(f"/t/{task.pk}", "change-row", self.boss)))
        addresses = [
            f"/t/{task.pk}",
            "/p/HALL/tasks",
            "/p/HALL/new-task",
            "/p/HALL/tasks?with_inside=on",
        ]
        addresses += [
            "/p/HALL/tasks?filter_field=Opinion&filter_value=x",
            "/my-tasks",
            f"/search?search={task.pk}",
        ]
        for client in (self.wim, self.rita, self.guest):
            for address in addresses:
                page = client.get(address).content.decode()
                for word in (
                    "Opinion",
                    'Expensive"',
                    "Expensive<",
                    "Cost",
                    "Bill",
                    "42.00",
                    "Silent",
                ):
                    self.assertNotIn(word, page, address)
        self.assertEqual(self.edit(task, title="x", **{secret.key: ""}).status_code, 302)
        self.assertEqual(self.values(task)["Opinion"], "Expensive")

    def test_worker_is_not_disturbed_by_what_they_cannot_see(self):
        secret = self.field("Opinion", managers_only="on")
        task = self.new_task()
        opened = {"title": "By Wim", "status": "new", "version": task.version}
        self.change(task, self.boss, **{secret.key: "Bad"})
        self.assertEqual(self.wim.post(f"/t/{task.pk}", TASK | opened).status_code, 302)
        task.refresh_from_db()
        opened["version"] = task.version
        self.change(task, self.boss, **{secret.key: "Good", "percent": "10"})
        answer = self.wim.post(f"/t/{task.pk}", TASK | opened)
        self.refuse(answer, "Not saved", status=409)
        self.assertNotContains(answer, "Opinion", status_code=409)
        self.assertEqual(self.values(task)["Opinion"], "Good")

    def test_manager_here_and_reader_there(self):
        secret = self.field("Opinion", managers_only="on", in_list="on")
        self.join(self.roof, "boss", "reader")
        for project in ("HALL", "ROOF"):
            task = self.new_task(project, title=project)
            self.change(task, self.admin, **{secret.key: "Bad"})
        query = "?with_inside=on"
        self.assertEqual(self.columns(query, self.boss), [{"Opinion": "Bad"}, {"Opinion": ""}])
        query += "&filter_field=Opinion&filter_value=bad"
        self.assertEqual(self.titles(self.boss, f"/p/HALL/tasks{query}"), ["HALL"])
        self.assertEqual(self.columns("", self.boss, "ROOF"), [{}])


class OwnListTest(CustomTest):
    def test_filter(self):
        fields = {
            "Supplier": self.field("Supplier", for_types=["Purchase"], in_list="on"),
            "Amount": self.field("Amount", "number"),
            "Paid": self.field("Paid", "yes/no", for_types=["Purchase"], in_list="on"),
            "Until": self.field("Until", "date"),
            "Store": self.field("Store", "choice", entries="Store\nMain store"),
        }
        make = lambda title, kind="Purchase", **own: self.new_task(
            title=title, type=kind, **{fields[name].key: value for name, value in own.items()}
        )
        make("a", Supplier="Oak Ltd", Amount="12.50", Paid="yes", Store="Main store")
        make("b", Supplier="Zürn & Söhne", Until="2027-05-14", Store="Store")
        make("c", "Task")
        for name, value, expected in (
            ("", "x", "abc"),
            ("Supplier", "", "abc"),
            ("Unknown", "x", "abc"),
            ("Supplier", "oak", "a"),
            ("Supplier", "SÖHNE zürn", "b"),
            ("Supplier", "elm", ""),
            ("Amount", "12,5", "a"),
            ("Amount", "12", ""),
            ("Amount", "x", ""),
            ("Paid", "yes", "a"),
            ("Paid", "no", "b"),
            ("Paid", "maybe", ""),
            ("Until", "2027-05-14", "b"),
            ("Store", "store", "b"),
            ("Store", "Main store", "a"),
        ):
            answer = self.wim.get("/p/HALL/tasks", {"filter_field": name, "filter_value": value})
            titles = re.findall(r'data-testid="open"[^>]*>(.*?)</a>', answer.content.decode())
            self.assertEqual("".join(titles), expected, (name, value))
        self.assertEqual(
            self.columns(),
            [
                {"Supplier": "Oak Ltd", "Paid": "yes"},
                {"Supplier": "Zürn & Söhne", "Paid": "no"},
                {"Supplier": "", "Paid": ""},
            ],
        )

    def test_without_own_fields_the_page_is_as_before(self):
        self.new_task()
        self.assertNotContains(self.wim.get("/p/HALL/tasks"), "data-field")

    def test_copy_has_the_values(self):
        field = self.field("Supplier", for_types=["Purchase"])
        task = self.new_task(type="Purchase", **{field.key: "Oak Ltd"})
        self.change(task, type="Task")
        copy = Task.objects.get(pk=self.wim.post(f"/t/{task.pk}/copy").url.split("/")[-1])
        self.change(copy, type="Purchase")
        self.assertEqual(self.values(copy), {"Supplier": "Oak Ltd"})

    def test_two_people_at_once(self):
        colour, size = self.field("Colour"), self.field("Size", for_types=["Purchase"])
        task = self.new_task(type="Purchase")
        opened = TASK | {"type": "Purchase", "status": "new", "version": task.version}
        self.change(task, **{colour.key: "red"})
        answer = self.wim.post(f"/t/{task.pk}", opened | {colour.key: "blue", size.key: "big"})
        self.refuse(answer, "Not saved", status=409)
        self.assertEqual(answer.context["not_taken"], [("Colour", "blue")])
        self.assertContains(answer, 'value="big"', status_code=409)
        self.assertContains(answer, 'value="red"', status_code=409)
        self.change(task, type="Task")
        answer = self.wim.post(
            f"/t/{task.pk}", opened | {colour.key: "red", size.key: "big", "version": 2}
        )
        self.assertEqual(answer.context["not_taken"], [("Size", "big")])
