import re

from django.test import Client

from boards.models import Board
from screens.models import Screen
from tests.test_rules import RuleTest


class ScreenTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "wim", "manager")
        self.join(self.roof, "wim", "manager")
        self.new_task(title="Sweep", assignee=self.user("wim").pk)
        entries = {"table_name": "Load", "query": "rows=assignee&across=status&status=all"}
        self.assertEqual(self.wim.post("/table/save", entries).status_code, 302)
        for key in ("HALL",):
            entries = {"name": "Wall", "statuses": "new, done", "lanes": "none"}
            self.assertEqual(self.wim.post(f"/p/{key}/boards", entries).status_code, 302)
        self.wim.post("/dashboard/blocks", {"block": "my tasks"})

    def offered(self, client):
        page = client.get("/screens").content.decode()
        found = re.search(r'data-testid="what".*?</select>', page, re.DOTALL)
        return (
            {name: value for value, name in re.findall(r'value="([^"]+)"[^>]*>([^<]*)<', found[0])}
            if found
            else {}
        )

    def add(self, name):
        answer = self.wim.post("/screens", {"what": self.offered(self.wim)[name]})
        self.assertRedirects(answer, "/screens")
        page = self.wim.get("/screens").content.decode()
        return re.search(
            rf'data-testid="screen-link" href="http://testserver(/[^"]*{Screen.objects.last().secret})"',
            page,
        )[1]

    def test_each_kind(self):
        self.assertEqual(set(self.offered(self.wim)), {"Load", "Wall", "Dashboard"})
        self.assertEqual(self.offered(self.guest), {})
        for name, text in (("Load", "wim"), ("Wall", "Sweep"), ("Dashboard", "Sweep")):
            with self.subTest(name):
                answer = Client().get(self.add(name))
                self.assertContains(answer, text)
                page = answer.content.decode()
                without = re.sub(r'<form class="language.*?</form>', "", page, flags=re.DOTALL)
                self.assertFalse(re.findall(r"<(?:a|form|button|input|select|textarea)\b", without))
                self.assertIn("screen.js", page)

    def test_only_this_page_in_a_frame(self):
        answer = Client().get(self.add("Wall"))
        self.assertNotIn("X-Frame-Options", answer)
        self.assertNotIn("frame-ancestors", answer["Content-Security-Policy"])
        for client, address in ((self.wim, "/projects"), (Client(), "/login"), (Client(), "/api-help"),
                                (Client(), "/screen/nonsense"), (self.wim, "/screens")):  # fmt: skip
            answer = client.get(address)
            self.assertEqual(answer["X-Frame-Options"], "DENY", address)
            self.assertIn("frame-ancestors 'none'", answer["Content-Security-Policy"])

    def test_withdraw(self):
        address = self.add("Wall")
        withdraw = f"/screens/{Screen.objects.get().pk}/withdraw"
        self.assertEqual(self.rita.post(withdraw).status_code, 404)
        self.assertEqual(Client().get(address).status_code, 200)
        self.wim.post(withdraw)
        self.assertEqual(Client().get(address).status_code, 404)

    def test_only_what_the_owner_sees(self):
        entries = {"name": "Tiles", "statuses": "new, done", "lanes": "none"}
        self.wim.post("/p/ROOF/boards", entries)
        address = self.add("Tiles")
        self.roof.memberships.all().delete()
        self.assertEqual(Client().get(address).status_code, 404)
        address = self.add("Wall")
        self.user("wim").set_locked(True)
        self.assertEqual(Client().get(address).status_code, 404)

    def test_only_reading(self):
        address = self.add("Wall")
        self.assertEqual(Client().post(address).status_code, 405)

    def test_gone_with_what_it_shows(self):
        address = self.add("Wall")
        self.wim.post(f"/p/HALL/boards/{Board.objects.get(name='Wall').pk}/delete")
        self.assertEqual(Client().get(address).status_code, 404)
        self.assertEqual(self.wim.get("/screens").status_code, 200)
