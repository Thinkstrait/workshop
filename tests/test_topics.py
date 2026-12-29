"""Topics and replies. Run: ./test.sh"""

import re

from projects.models import Project
from topics.models import Reply, Topic

from .test_structure import StructureTest


class TopicTest(StructureTest):
    def setUp(self):
        super().setUp()
        self.mara = self.sign_up("mara")
        self.join(self.hall, "mara", "manager")

    def topic(self, title="Which tiles?", client=None, text="Red or **blue**?"):
        answer = (client or self.rita).post("/p/HALL/topics", {"title": title, "text": text})
        self.assertRedirects(answer, "/p/HALL/topics")
        return Topic.objects.latest("pk")

    def reply(self, topic, text="Red", client=None):
        return (client or self.wim).post(f"/p/HALL/topics/{topic.pk}/replies", {"reply": text})

    def box(self, topic, name, on, client=None):
        return (client or self.mara).post(
            f"/p/HALL/topics/{topic.pk}/{name}", {name: "1" if on else "0"}
        )

    def order(self):
        return self.on_page("/p/HALL/topics", "open")

    def test_everybody_in_the_project_writes(self):
        topic = self.topic()
        self.assertEqual(self.reply(topic, client=self.rita).status_code, 302)
        self.assertEqual(self.reply(topic, client=self.admin).status_code, 302)
        self.refuse(self.reply(topic, " "), "Write something")
        self.refuse(self.wim.post("/p/HALL/topics", {"title": "", "text": "x"}), "needs a title")
        self.assertEqual(self.reply(topic, client=self.guest).status_code, 403)
        self.assertEqual(
            self.guest.post("/p/HALL/topics", {"title": "x", "text": "x"}).status_code, 403
        )
        page = self.guest.get(f"/p/HALL/topics/{topic.pk}")
        self.assertContains(page, "<strong>blue</strong>")
        self.assertNotContains(page, "add-reply")
        self.assertEqual(self.rita.get(f"/p/ROOF/topics/{topic.pk}").status_code, 404)
        Project.objects.update(public=False)
        for address in ("/p/HALL/topics", f"/p/HALL/topics/{topic.pk}"):
            self.assertEqual(self.guest.get(address).status_code, 404)

    def test_order(self):
        a, b, c = self.topic("A"), self.topic("B"), self.topic("C")
        self.assertEqual(self.order(), ["C", "B", "A"])
        self.reply(a)
        self.assertEqual(self.order(), ["A", "C", "B"])
        self.assertEqual(self.box(b, "pinned", True, self.wim).status_code, 403)
        self.assertEqual(self.box(b, "pinned", True).status_code, 204)
        self.reply(c)
        self.assertEqual(self.order(), ["B", "C", "A"])
        self.box(b, "pinned", False)
        self.assertEqual(self.order(), ["C", "A", "B"])

    def test_closing(self):
        topic = self.topic()
        self.assertEqual(self.box(topic, "closed", True, self.rita).status_code, 403)
        self.box(topic, "closed", True)
        for client in (self.wim, self.mara):
            self.refuse(self.reply(topic, client=client), "closed")
        self.assertEqual(Reply.objects.count(), 0)
        self.box(topic, "closed", False)
        self.assertEqual(self.reply(topic).status_code, 302)

    def test_solution(self):
        topic, address = self.topic(), "/p/HALL/topics/{}/replies/{}/solution"
        self.reply(topic, "Red")
        self.reply(topic, "Blue")
        red, blue = topic.replies.all()
        for client in (self.wim, self.mara, self.admin):  # only who has asked
            answer = client.post(address.format(topic.pk, red.pk), {"marked": "1"})
            self.assertEqual(answer.status_code, 403)
        for reply in (red, blue):
            self.rita.post(address.format(topic.pk, reply.pk), {"marked": "1"})
            self.assertEqual(
                self.on_page(f"/p/HALL/topics/{topic.pk}", "solution-text"), [reply.text]
            )
        other = self.topic("Other")
        self.assertEqual(
            self.rita.post(address.format(other.pk, red.pk), {"marked": "1"}).status_code, 404
        )
        self.rita.post(address.format(topic.pk, blue.pk))
        page = self.rita.get(f"/p/HALL/topics/{topic.pk}").content.decode()
        self.assertNotIn("solution-text", page)
        self.assertEqual(len(re.findall('data-testid="solution"', page)), 2)
