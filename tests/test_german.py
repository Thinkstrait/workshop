"""The application in German: the choice, days and amounts, names, and that no text is missing.
Run: ./test.sh tests.test_german"""

import ast
import json
import re
from html import unescape
from itertools import product

from django.conf import settings
from django.template import engines
from django.test import Client, SimpleTestCase
from django.utils import translation

from custom.models import Field, Status, TaskType
from hooks.models import Hook
from hours.models import Entry, WorkKind
from inbox.models import Wanted
from workshop import says
from workshop.amounts import show_money
from workshop.forms import BaseForm
from workshop.templatetags.saying import SayNode

from .test_rules import TASK, RuleTest

HERE = settings.BASE_DIR
HOLE = re.compile(r"\{(\w+)\}|<(\d+)/?>")


def _texts(node):
    """All that an expression can be, if it is made of plain texts"""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return _texts(node.body) + _texts(node.orelse)
    if isinstance(node, ast.JoinedStr):
        parts = [
            _texts(part.value if isinstance(part, ast.FormattedValue) else part)
            for part in node.values
        ]
        return ["".join(one) for one in product(*parts)]
    return []


def messages_in_python():
    for path in sorted(HERE.rglob("*.py")):
        parts = path.relative_to(HERE).parts
        if parts[0] in (".venv", "tests", "data") or "migrations" in parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args:
                if node.func.id in ("say", "later"):
                    yield from ((text, path.name) for text in _texts(node.args[0]))


def messages_in_templates():
    engine = engines["django"].engine
    folder = HERE / "templates"
    for path in sorted(folder.rglob("*.*")):
        name = path.relative_to(folder).as_posix()
        for node in engine.get_template(name).nodelist.get_nodes_by_type(SayNode):
            yield from ((text, name) for text in node.messages())


class TextTest(SimpleTestCase):
    german = json.loads((HERE / "workshop/german.json").read_text())

    def test_nothing_is_missing(self):
        found = [*messages_in_python(), *messages_in_templates()]
        self.assertGreater(len(found), 3000)
        letters = [
            (text, where) for text, where in found if re.search("[A-Za-z]", HOLE.sub("", text))
        ]
        self.assertEqual([one for one in letters if one[0] not in self.german], [])

    def test_the_same_values_in_both(self):
        for english, german in self.german.items():
            self.assertEqual(set(HOLE.findall(english)), set(HOLE.findall(german)), english)

    def test_scripts(self):
        german = (HERE / "static/de.js").read_text()
        known = set(re.findall(r'^  ("(?:[^"\\]|\\.)*"): ', german, re.MULTILINE))
        used = set()
        for path in (HERE / "static").glob("*.js"):
            if path.name != "de.js":
                used |= set(re.findall(r'\bsay\(("(?:[^"\\]|\\.)*")', path.read_text()))
        self.assertGreater(len(used), 15)
        self.assertEqual(used - known, set())

    def test_forms_do_not_remember_a_language(self):
        """What a form has from the start is made once, when the program starts: later(), not say()"""
        waiting, forms = [BaseForm], []
        while waiting:
            forms.append(waiting.pop())
            waiting += forms[-1].__subclasses__()
        self.assertGreater(len(forms), 50)
        for form in forms:
            for name, field in form.base_fields.items():
                texts = [
                    field.label,
                    field.help_text,
                    getattr(field, "empty_label", ""),
                    *field.error_messages.values(),
                ]
                for text in texts:
                    if text and isinstance(text, str):
                        self.fail(f"{form.__name__}.{name}: “{text}” is always English")

    def test_the_help_for_programs_has_the_same_examples(self):
        examples = [
            re.findall(
                "<pre.*?</pre>", (HERE / f"templates/api/{name}.html").read_text(), re.DOTALL
            )
            for name in ("help", "help_de")
        ]
        self.assertTrue(examples[0])
        self.assertEqual(*map(len, examples))

    def test_what_is_kept_can_be_read_in_both(self):
        said = says.say(
            "{name}, {kind}: {time} hours", name="Wim", kind=says.later("work"), time="2:00"
        )
        with translation.override("de"):
            self.assertEqual(says.unpack(says.pack(said)), "Wim, Arbeit: 2:00 Stunden")
            german = says.pack(
                says.say("{name}, {kind}: {time} hours", name="Wim", kind="x", time="2:00")
            )
        self.assertEqual(says.unpack(german), "Wim, x: 2:00 hours")


class GermanTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "rita", "manager")

    def choose(self, client, language="de", at="/my-tasks"):
        answer = client.post(
            "/language",
            {"language": language, "next": at},
            headers={"referer": f"http://testserver{at}"},
        )
        self.assertRedirects(answer, at, fetch_redirect_response=False)

    def page(self, client, address):
        return unescape(client.get(address).content.decode())

    def test_choice_stays_on_another_computer(self):
        self.assertIn("My tasks", self.page(self.wim, "/my-tasks"))
        self.choose(self.wim)
        page = self.page(self.wim, "/my-tasks")
        self.assertIn('<html lang="de">', page)
        self.assertIn("Meine Aufgaben", page)
        other = Client()
        other.post("/login", {"email": "wim@example.org", "password": "long enough"})
        self.assertIn("Meine Aufgaben", self.page(other, "/my-tasks"))
        self.assertIn("My tasks", self.page(self.rita, "/my-tasks"))
        self.choose(self.wim, "en")
        self.assertIn("My tasks", self.page(other, "/my-tasks"))

    def test_before_signing_in(self):
        german = Client(headers={"accept-language": "de-AT,de;q=0.9,en;q=0.5"})
        self.assertIn("Anmelden", self.page(german, "/login"))
        self.assertIn(
            "Sign in", self.page(Client(headers={"accept-language": "fr,en;q=0.5"}), "/login")
        )
        self.assertIn("Sign in", self.page(Client(), "/login"))
        self.choose(german, "en", "/login")
        self.assertIn("Sign in", self.page(german, "/login"))
        answer = Client(headers={"accept-language": "de"}).post(
            "/login", {"email": "x@example.org", "password": "x"}
        )
        self.assertRefused(answer, "Die E-Mail-Adresse oder das Passwort ist falsch.", 422)

    def test_every_page_has_the_choice(self):
        for client, address in (
            (Client(), "/login"),
            (Client(), "/signup"),
            (self.wim, "/week"),
            (self.rita, "/p/HALL"),
            (self.wim, "/nowhere"),
        ):
            self.assertIn('data-testid="language"', self.page(client, address), address)

    def test_days_typed_both_ways(self):
        self.choose(self.wim)
        for typed in ("14.05.2027", "14.5.2027", "2027-05-14"):
            task = self.new_task(due=typed)
            self.assertEqual(str(task.due), "2027-05-14")
        page = self.page(self.wim, f"/t/{task.pk}")
        self.assertIn('value="14.05.2027"', page)
        self.assertNotIn(
            "2027-05-14", re.sub(r'data-[\w-]+="[^"]*"', "", page.partition("<main")[2])
        )
        self.assertEqual(
            self.wim.post("/p/HALL/new-task", TASK | {"due": "31.02.2027"}).status_code, 422
        )
        # In English nothing changes.
        self.assertEqual(
            self.rita.post("/p/HALL/new-task", TASK | {"due": "14.05.2027"}).status_code, 422
        )

    def test_amounts(self):
        with translation.override("de"):
            self.assertEqual(
                [show_money(n) for n in (0, 123450, -119000)], ["0,00", "1.234,50", "-1.190,00"]
            )
        self.choose(self.rita)
        for typed in ("1.234,50", "1234,50", "1234.50"):
            fields = {
                "day": "14.05.2026", "cost_kind": "material", "amount": "1", "unit": "", "price": typed,
                "text": "Wood", "task_number": "",
            }  # fmt: skip
            answer = self.rita.post("/p/HALL/costs", fields)
            self.assertEqual(answer.status_code, 302, self.error(answer))
        page = self.page(self.rita, "/p/HALL/costs")
        self.assertEqual(len(re.findall(r">\s*1\.234,50\s*<", page)), 6)  # price and sum
        self.assertNotIn("1234.50<", page)

    def test_names(self):
        self.admin.post("/types", {"name": "Fault", "german_name": "Mangel"})
        self.admin.post("/types", {"name": "Idea", "german_name": ""})
        self.admin.post(
            "/statuses",
            {"name": "ordered", "german_name": "bestellt", "place": "open", "closed": ""},
        )
        self.assertEqual(TaskType.objects.get(name="Fault").german_name, "Mangel")
        self.assertEqual(Status.objects.get(name="ordered").german_name, "bestellt")
        task = self.new_task(type="Fault")
        self.assertIn("Fault", self.page(self.wim, "/p/HALL/tasks").partition("<main")[2])
        self.choose(self.wim)
        page = self.page(self.wim, f"/t/{task.pk}")
        self.assertRegex(page, r'<option value="Fault"[^>]*>Mangel<')
        self.assertRegex(page, r'<option value="Idea"[^>]*>Idea<')
        self.assertRegex(page, r'<option value="ordered"[^>]*>bestellt<')
        # For scripts it is always the English name, also as something to choose.
        self.assertContains(self.wim.get("/tasks.csv"), ",Fault,")

    def test_built_in_names(self):
        first = TaskType.objects.get(name="Task")
        self.admin.post(f"/types/{first.pk}", {"name": "Task", "german_name": "Aufgabe"})
        done = Status.objects.get(name="done")
        address = f"/statuses/{done.pk}/german-name"
        self.assertRedirects(self.admin.post(address, {"german_name": "erledigt"}), "/statuses")
        self.assertRefused(self.admin.post(address, {"german_name": "NEW"}), "", 422)
        self.assertEqual(self.wim.get(address).status_code, 403)
        self.assertEqual(self.admin.get("/statuses/99/german-name").status_code, 404)
        self.assertEqual(Status.objects.get(name="done").german_name, "erledigt")
        self.choose(self.admin)
        page = self.page(self.admin, f"/t/{self.new_task().pk}")
        self.assertRegex(page, r'<option value="done"[^>]*>erledigt<')
        self.assertRegex(page, r'<option value="new"[^>]*>new<')
        self.assertEqual(TaskType.objects.get(name="Task").german_name, "Aufgabe")

    def test_own_field(self):
        self.admin.post(
            "/fields", {"name": "Colour", "german_name": "Farbe", "kind": "text", "types": "Task"}
        )
        self.assertEqual(Field.objects.get().german_name, "Farbe")
        task = self.new_task()
        self.assertIn("Colour", self.page(self.wim, f"/t/{task.pk}"))
        self.choose(self.wim)
        self.assertIn("Farbe", self.page(self.wim, f"/t/{task.pk}"))

    def test_inbox_and_history_in_the_language_of_the_reader(self):
        self.choose(self.rita)
        task = self.new_task(assignee=self.user("rita").pk, title="Gutter")
        self.assertIn("mir gegeben", self.page(self.rita, "/inbox"))
        self.save(self.rita, task, priority="high")
        self.assertIn("Priorität", self.page(self.rita, f"/t/{task.pk}"))
        english = self.page(self.wim, f"/t/{task.pk}")
        self.assertIn("priority", english)
        self.assertNotIn("Priorität", english)
        self.choose(self.rita, "en")
        self.assertIn("given to me", self.page(self.rita, "/inbox"))

    def test_words_that_are_kept_in_english(self):
        Wanted.objects.create(
            user=self.user("rita"), project=self.hall, reason="mentioned", wanted=False
        )
        hook = Hook.objects.create(
            owner=self.user("rita"), address="http://localhost:9/x", project=self.hall
        )
        error = "It answered with an error."
        hook.sent.create(event="comment", about="task 1", thing=1, body="{}", problem=error)
        self.choose(self.rita)
        self.assertRegex(
            self.page(self.rita, "/inbox-settings"), r"HALL</span> erwähnt: <b>nein</b>"
        )
        page = self.page(self.rita, f"/hooks/{hook.pk}/sent")
        for text in ("Es hat mit einem Fehler geantwortet.", ">Aufgabe 1<", ">keine<"):
            self.assertIn(text, page)

    def test_nothing_changes_in_files(self):
        task = self.new_task(due="2027-05-14", estimate="2.5")
        Entry.objects.create(
            task=task,
            user=self.user("wim"),
            day="2026-05-14",
            minutes=90,
            kind=WorkKind.objects.first(),
        )
        addresses = [
            "/tasks.csv",
            "/p/HALL/tasks.csv",
            "/hours.csv",
            "/table.csv?rows=assignee&across=type&cell_shows=number",
        ]
        before = [self.wim.get(address).content for address in addresses]
        self.choose(self.wim)
        self.assertEqual([self.wim.get(address).content for address in addresses], before)
        self.assertIn(b"2027-05-14", before[0])
        text = self.page_of_key()
        bearer = {"authorization": f"Bearer {text}", "accept-language": "de"}
        answer = Client(headers=bearer).get(f"/api/tasks/{task.pk}").json()
        self.assertEqual(
            (answer["due"], answer["status"], answer["priority"]), ("2027-05-14", "new", "normal")
        )
        wrong = Client(headers=bearer).get("/api/tasks/999").json()
        self.assertNotIn("nicht", json.dumps(wrong))

    def page_of_key(self):
        page = self.wim.post("/keys", {"name": "Skript"}).content.decode()
        return re.search(r'data-testid="new-key">([^<]+)<', page)[1]

    def test_languages_that_do_not_exist(self):
        self.assertIn(self.wim.post("/language", {"language": "fr"}).status_code, (302, 400, 422))
        self.assertIn("My tasks", self.page(self.wim, "/my-tasks"))
        answer = self.wim.post("/language", {"language": "de", "next": "//example.com/x"})
        self.assertNotIn("example.com", answer.url)

    def test_what_a_page_sends_is_the_same(self):
        """The values behind the choices are English in both languages, also for scripts."""
        self.wim.post("/table/save", {"query": "rows=assignee&across=type", "table_name": "Load"})
        self.wim.post(
            "/p/HALL/meetings",
            {
                "title": "Site",
                "day": "2027-05-14",
                "begin": "9:00",
                "minutes": "60",
                "repeat": "none",
            },
        )
        addresses = [
            "/table",
            "/p/HALL/new-task",
            "/tasks",
            "/p/HALL/meetings",
            "/hours",
            "/inbox-settings",
            "/absences",
        ]
        values = lambda page: re.findall(r'<option value="([^"]*)"', page)
        before = [values(self.page(self.wim, address)) for address in addresses]
        self.choose(self.wim)
        for address, english in zip(addresses, before):
            self.assertEqual(values(self.page(self.wim, address)), english, address)
        self.assertIn("Monday", sum(before, []))
