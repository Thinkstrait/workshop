"""Asking for a decision. Run: ./test.sh tests.test_approvals"""

from datetime import timedelta
from itertools import product

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from approvals.models import Answer, Approval, Result, Rule
from approvals.services import result_of
from people.models import User

from .test_clients import ClientTest


class ResultTest(SimpleTestCase):
    def test_certain_means_that_no_later_answer_changes_it(self):
        """Compared with trying out all that the others could still say"""
        final = {
            Rule.ALL: lambda yes, count: yes == count,
            Rule.ONE: lambda yes, count: yes >= 1,
            Rule.HALF: lambda yes, count: yes * 2 > count,
        }
        for count in range(1, 5):
            for rule, answers in product(Rule, product(["", *Answer], repeat=count)):
                left = answers.count("")
                yes = answers.count(Answer.AGREED)
                possible = {final[rule](yes + more, count) for more in range(left + 1)}
                expected = Result.OPEN
                if len(possible) == 1:
                    expected = Result.AGREED if possible.pop() else Result.REFUSED
                self.assertEqual(result_of(rule, answers), expected, (rule, answers))


class ApprovalTest(ClientTest):
    def setUp(self):
        super().setUp()
        self.cleo, self.dora = self.client_of(), self.client_of("Dora")
        self.task = self.new_task(title="Hidden title")
        self.address = f"/t/{self.task.pk}"

    def person(self, name):
        return User.objects.get(name=name)

    def ask(self, *names, client=None, expected=302, **fields):
        entries = {
            "question": "Is the colour all right?", "approver": [self.person(name).pk for name in names],
            "rule": "all", "last_day": "", "without_answer": "refused",
        } | fields  # fmt: skip
        answer = (client or self.wim).post(self.address + "/approvals", entries)
        self.assertEqual(answer.status_code, expected, self.error(answer))
        return Approval.objects.latest("pk") if expected == 302 else answer

    def say(self, client, approval, reason=None):
        """Agrees, or refuses with the reason"""
        entries = (
            {"answer": "agree"} if reason is None else {"answer": "refuse", "refuse_reason": reason}
        )
        for_client = client in (self.cleo, self.dora)
        address = (
            f"/client/approvals/{approval.pk}"
            if for_client
            else f"{self.address}/approvals/{approval.pk}"
        )
        return client.post(address, entries)

    def result(self):
        return self.on_page(self.address, "result")[0]

    def test_all(self):
        one = self.ask("Cleo", "wim")
        self.say(self.cleo, one)
        self.assertEqual(self.result(), "open")
        self.say(self.wim, one)
        self.assertEqual(self.result(), "agreed")
        rows = self.on_page(self.address, "vote-row")
        self.assertEqual(len(rows), 2)
        self.assertTrue(
            any("Cleo agreed" in row and "2027-05-03 09:00" in row for row in rows), rows
        )

    def test_one_refusal_is_enough_against_all(self):
        one = self.ask("Cleo", "Dora", "wim")
        self.say(self.cleo, one, "Too dark")
        self.assertEqual(self.result(), "refused")
        self.assertIn("Too dark", self.on_page(self.address, "vote-row")[0])
        self.refuse(self.say(self.dora, one), "decided already")
        self.refuse(self.say(self.cleo, one), "decided already")
        self.assertEqual(self.on_page("/client", "waiting-row", self.dora), [])
        self.assertEqual(self.on_page(self.address, "agree"), [])

    def test_answer_can_be_changed_until_then(self):
        one = self.ask("Cleo", "Dora", "wim", rule="more than half")
        self.say(self.cleo, one, "No")
        self.say(self.cleo, one)
        self.say(self.wim, one)
        self.assertEqual(self.result(), "agreed")
        texts = list(self.task.changes.filter(field="approval").values_list("new", flat=True))
        self.assertEqual(sum("refused, No" in text for text in texts), 1)

    def test_refusing_needs_a_reason(self):
        one = self.ask("Cleo", "rita")
        for client in (self.cleo, self.rita):
            self.refuse(self.say(client, one, "  "), "reason")
        self.assertEqual(self.result(), "open")

    def test_only_those_who_were_asked(self):
        one = self.ask("Cleo", "wim")
        self.assertEqual(self.dora.get(f"/client/approvals/{one.pk}").status_code, 404)
        self.assertEqual(self.say(self.dora, one).status_code, 404)
        self.assertEqual(self.say(self.rita, one).status_code, 403)
        self.assertEqual(self.say(self.admin, one).status_code, 403)

    def test_client_sees_nothing_of_the_task(self):
        file = SimpleUploadedFile("colour.png", b"abc")
        one = self.ask("Cleo", "wim", "rita", files=file, is_condition="on")
        self.say(self.wim, one, "They still owe us money")
        one.refresh_from_db()
        waiting = self.ask("Cleo")
        self.assertEqual(len(self.on_page("/client", "waiting-row", self.cleo)), 1)
        for approval in (one, waiting):
            page = self.cleo.get(f"/client/approvals/{approval.pk}").content.decode()
            for text in ("Hidden title", "owe us", f"/t/{self.task.pk}", "finished before"):
                self.assertNotIn(text, page)
        address = f"/client/approvals/{one.pk}/files/{one.files.get().pk}"
        self.assertEqual(b"".join(self.cleo.get(address).streaming_content), b"abc")
        self.assertEqual(self.dora.get(address).status_code, 404)

    def test_last_day(self):
        for without in ("agreed", "refused"):
            one = self.ask("Cleo", "wim", last_day="2027-05-05", without_answer=without)
            self.say(self.wim, one)
            self.daily("2027-05-05")
            one.refresh_from_db()
            self.assertEqual(one.result, "open")
            self.daily("2027-05-06")
            one.refresh_from_db()
            self.assertEqual(one.result, without)
            rows = self.on_page(self.address, "vote-row")[-2:]
            self.assertTrue(
                any("without an answer until the last day" in row for row in rows), rows
            )
        self.refuse(self.ask("Cleo", last_day="2027-05-02", expected=422), "over already")

    def test_after_the_last_day_it_is_too_late(self):
        """The daily work happens before the first page of the new day."""
        one = self.ask("Cleo", last_day="2027-05-05", without_answer="refused")
        self.now += timedelta(days=3)
        self.refuse(self.say(self.cleo, one), "decided already")

    def test_condition(self):
        one = self.ask("Cleo", is_condition="on")
        self.refuse(self.edit(self.task, status="done"), "all right?")
        self.change(self.task, status="in progress")
        self.say(self.cleo, one)
        self.change(self.task, status="done")

    def test_refused_condition_can_be_dropped_by_a_manager(self):
        one = self.ask("Cleo", is_condition="on")
        self.say(self.cleo, one, "Never")
        self.refuse(self.edit(self.task, status="done"), "all right?")
        address = f"{self.address}/approvals/{one.pk}/no-condition"
        self.assertEqual(self.rita.post(address).status_code, 403)
        self.wim.post(address)
        self.change(self.task, status="done")

    def test_cannot_be_got_round(self):
        """Neither the board nor the table closes a task that waits for an approval."""
        self.ask("Cleo", is_condition="on")
        self.wim.post(f"/t/{self.task.pk}/status", {"status": "done"})
        self.wim.post("/table/tasks", {"task": self.task.pk, "field": "status", "value": "done"})
        self.task.refresh_from_db()
        self.assertFalse(self.task.status.closed)

    def test_wrong_entries(self):
        for change, reason in (
            ({"question": ""}, "what has to be decided"), ({"rule": "x"}, "from the list"),
            ({"approver": []}, "at least one"), ({"approver": [self.person("guest").pk + 999]}, "can't be asked"),
            ({"last_day": "soon"}, "Last day"),
        ):  # fmt: skip
            self.refuse(self.ask("Cleo", expected=422, **change), reason)
        self.assertFalse(Approval.objects.exists())

    def test_who_can_be_asked(self):
        self.client_of("Rolf", "ROOF", self.rita)
        page = self.wim.get(self.address).content.decode()
        for name in ("Cleo", "Dora", "wim", "rita"):
            self.assertRegex(page, rf'data-testid="approver"[^>]*> {name}</label>')
        self.assertNotIn("Rolf", page)
        self.ask("Rolf", expected=422)
        self.assertEqual(self.on_page(self.address, "ask", self.rita), [])
        self.ask("Cleo", client=self.rita, expected=403)
