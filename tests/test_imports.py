import re
from html import unescape

from django.core.files.uploadedfile import SimpleUploadedFile

from custom.models import Field
from imports.models import Import
from tasks.models import Task
from tests.test_rules import RuleTest


class ImportTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "wim", "manager")
        self.join(self.hall, "rita", "worker")

    def found(self, page, name):
        return [
            unescape(text.strip())
            for text in re.findall(rf'data-testid="{name}"[^>]*>(.*?)</', page, re.DOTALL)
        ]

    def upload(self, text, status=302):
        """The columns: {heading: field}"""
        content = text if isinstance(text, bytes) else text.encode()
        answer = self.wim.post("/p/HALL/import", {"file": SimpleUploadedFile("t.csv", content)})
        self.assertEqual(answer.status_code, status, self.error(answer))
        if status != 302:
            return answer
        self.address = answer.url
        page = self.wim.get(answer.url).content.decode()
        fields = re.findall(r'<select name="field-\d+".*?</select>', page, re.DOTALL)
        chosen = [re.search(r'value="([^"]*)" selected', one) for one in fields]
        self.columns = [one[1] if one else "" for one in chosen]
        return dict(zip(self.found(page, "heading"), self.columns, strict=True))

    def check(self, skip=False, status=200):
        """(new, changed, [(line, reason)])"""
        self.entries = {f"field-{i}": name for i, name in enumerate(self.columns)}
        if skip:
            self.entries["skip_errors"] = "on"
        answer = self.wim.post(self.address, self.entries | {"check": "1"})
        self.assertEqual(answer.status_code, status, self.error(answer))
        page = answer.content.decode()
        seen = re.search(r'name="seen" value="(\w*)"', page)
        self.entries |= {"import": "1", "seen": seen[1] if seen else ""}
        errors = list(zip(self.found(page, "line"), self.found(page, "reason"), strict=True))
        numbers = [int(self.found(page, name)[0]) for name in ("new-count", "changed-count")]
        return *numbers, errors

    def bring_in(self, text, skip=False):
        self.upload(text)
        counts = self.check(skip)
        answer = self.wim.post(self.address, self.entries)
        self.assertRedirects(answer, "/p/HALL/imports", msg_prefix=self.error(answer) or "")
        return counts

    def undo(self, status=302):
        done = Import.objects.exclude(done_at=None).filter(undone_at=None).latest("done_at")
        answer = self.wim.post(f"/p/HALL/imports/{done.pk}/undo")
        self.assertEqual(answer.status_code, status, self.error(answer))
        return answer

    def titles(self):
        return list(Task.objects.order_by("pk").values_list("title", flat=True))


class ReadingTest(ImportTest):
    def test_guessed_from_the_headings(self):
        Field.objects.create(name="Colour", kind="text")
        found = self.upload("Title;Due date;Assigned to;Colour;Something\nx;;;;\n")
        self.assertEqual(
            {name: field for name, field in found.items() if name != "Colour"},
            {"Title": "title", "Due date": "due", "Assigned to": "assignee", "Something": ""},
        )
        self.assertTrue(found["Colour"])

    def test_forms_of_the_file(self):
        for separator in ",;":
            for coding in ("utf-8", "utf-8-sig", "cp1252"):
                with self.subTest(separator + coding):
                    Task.objects.all().delete()
                    rows = [
                        ["title", "description", "start", "due"],
                        ['"Tür, ""blau""; neu"', '"one\ntwo"', "14.05.2027", "2027-05-15"],
                    ]
                    text = "\r\n".join(separator.join(row) for row in rows)
                    self.assertEqual(self.bring_in(text.encode(coding)), (1, 0, []))
                    task = Task.objects.get()
                    self.assertEqual(task.title, 'Tür, "blau"; neu')
                    self.assertEqual(task.description.split(), ["one", "two"])
                    self.assertEqual((str(task.start), str(task.due)), ("2027-05-14", "2027-05-15"))

    def test_people_by_email_or_name(self):
        self.bring_in("title,assignee\na,WIM@example.org\nb,rita\nc,\n")
        found = Task.objects.order_by("pk").values_list("assignee__name", flat=True)
        self.assertEqual(list(found), ["wim", "rita", None])

    def test_no_file(self):
        self.assertRefused(self.upload("", status=422), "", 422)
        self.assertRefused(self.guest.get("/p/HALL/import"), "", 403)


class BringingTest(ImportTest):
    def test_parents_that_come_later(self):
        self.bring_in("title,reference,parent\nkid,K,P\ngrandkid,G,K\ntop,P,\n")
        kid, top = Task.objects.get(title="kid"), Task.objects.get(title="top")
        self.assertEqual(kid.parent, top)
        self.assertEqual(Task.objects.get(title="grandkid").parent, kid)

    def test_circle(self):
        self.upload("title,reference,parent\na,A,B\nb,B,A\n")
        self.assertEqual(len(self.check()[2]), 2)

    def test_changed_by_number_or_reference(self):
        task = self.new_task(title="old")
        self.bring_in(f"number,title,priority\n{task.pk},new,high\n,other,\n")
        self.assertEqual(self.titles(), ["new", "other"])
        task.refresh_from_db()
        self.assertEqual((task.priority, task.version), ("high", 2))
        self.bring_in("reference,title\nA,first\n")
        self.assertEqual(self.bring_in("reference,title\nA,second\nB,third\n"), (1, 1, []))
        self.assertEqual(self.titles(), ["new", "other", "second", "third"])

    def test_nothing_happens_before_yes(self):
        self.upload("title\na\n")
        self.assertEqual(self.check(), (1, 0, []))
        self.assertEqual(self.titles(), [])

    def test_all_or_only_the_right_ones(self):
        text = 'title,due,assignee\ngood,2027-05-14,\nbad,31.02.2027,nobody\n,,\n"x\ny",,\nworse,,guest\n'
        self.upload(text)
        errors = self.check()[2]
        self.assertEqual([line for line, _ in errors][0], "3")
        self.assertIn("ast day", errors[0][1])
        answer = self.wim.post(self.address, self.entries)
        self.assertEqual(answer.status_code, 422)
        self.assertEqual(self.titles(), [])
        self.bring_in(text, skip=True)
        self.assertIn("good", self.titles())
        self.assertNotIn("bad", self.titles())

    def test_rules_of_the_pages(self):
        self.upload("title,start,due,status\na,2027-05-14,2027-05-10,\nb,,,nope\n")
        self.assertEqual([line for line, _ in self.check()[2]], ["2", "3"])

    def test_own_fields(self):
        Field.objects.create(name="Colour", kind="text")
        number = Field.objects.create(name="Weight", kind="number", smallest=1)
        self.upload("title,Colour,Weight\na,red,2.5\nb,,0\n")
        self.assertEqual([line for line, _ in self.check()[2]], ["3"])
        self.check(skip=True)
        self.wim.post(self.address, self.entries)
        self.assertEqual(
            {v.field.name for v in Task.objects.get().values.all()}, {"Colour", number.name}
        )

    def test_two_columns_for_one_field(self):
        self.upload("title,x\na,b\n")
        self.columns = ["title", "title"]
        answer = self.wim.post(self.address, {"field-0": "title", "field-1": "title", "check": "1"})
        self.assertEqual(answer.status_code, 422)


class UndoTest(ImportTest):
    def test_undo(self):
        task = self.new_task(title="old", description="well", due="2027-05-14")
        before = Task.objects.filter(pk=task.pk).values("title", "due", "priority", "parent").get()
        self.bring_in(f"number,title,due,reference,parent\n{task.pk},new,2027-06-01,,P\n,x,,P,\n")
        self.assertEqual(self.titles(), ["new", "x"])
        self.undo()
        after = Task.objects.filter(pk=task.pk).values("title", "due", "priority", "parent").get()
        self.assertEqual(after, before)
        self.assertEqual(self.titles(), ["old"])
        page = self.wim.get("/p/HALL/imports").content.decode()
        self.assertEqual(len(re.findall('data-testid="import-row"', page)), 1)
        self.assertNotIn('data-testid="undo"', page)

    def test_not_when_somebody_has_changed_something(self):
        self.bring_in("title\na\nb\n")
        task = Task.objects.get(title="b")
        self.save(self.wim, task, title="c")
        self.assertRefused(self.undo(status=422), str(task.pk), 422)
        self.assertEqual(self.titles(), ["a", "c"])

    def test_not_when_somebody_has_worked_on_it(self):
        self.bring_in("title\na\n")
        self.wim.post(f"/t/{Task.objects.get().pk}/comments", {"comment": "hm"})
        self.assertRefused(self.undo(status=422), "comment", 422)

    def test_who(self):
        self.bring_in("title\na\n")
        address = f"/p/HALL/imports/{Import.objects.get().pk}/undo"
        self.assertEqual(self.guest.post(address).status_code, 403)
        self.assertEqual(self.titles(), ["a"])
