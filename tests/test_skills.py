"""Skills of people, and tasks that ask for them"""

import re
from datetime import date
from unittest.mock import patch

from custom.models import Status, Step, TaskType
from people.models import Team
from projects.models import TeamRole
from skills.models import PersonSkill, Skill

from .test_rules import RuleTest


class SkillsTest(RuleTest):
    def setUp(self):
        super().setUp()
        clock = patch("django.utils.timezone.localdate", lambda *args: date(2027, 5, 10))
        clock.start()
        self.addCleanup(clock.stop)
        self.join(self.hall, "guest", "worker")
        self.admin.post("/skills", {"name": "scaffolding"})
        self.admin.post("/skills", {"name": "roof"})
        self.scaffolding = Skill.objects.get(name="scaffolding")
        self.task = self.new_task(start="2027-05-17", due="2027-05-21", estimate="8")

    def give(self, name, skill="scaffolding", level=2, until=""):
        entries = {"person": self.user(name).pk, "level": level, "valid_until": until}
        answer = self.admin.post(
            "/skills/give", entries | {"skill": Skill.objects.get(name=skill).pk}
        )
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def need(self, skill="scaffolding", level=2, client=None):
        entries = {"skill": Skill.objects.get(name=skill).pk, "lowest_level": level}
        return (client or self.wim).post(f"/t/{self.task.pk}/skills", entries)

    def give_task(self, client, name, **more):
        self.task.refresh_from_db()
        days = {"start": self.task.start, "due": self.task.due, "estimate": 8}
        return self.save(client, self.task, assignee=self.user(name).pk, **days | more)

    def who(self):
        page = self.wim.get(f"/t/{self.task.pk}/who").content.decode()
        rows = re.findall(r'data-testid="person-row">(.*?)</tr>', page, re.DOTALL)
        return [re.search(r'class="main">(.*?)<', row)[1] for row in rows]


class SkillTest(SkillsTest):
    def test_only_the_administrator(self):
        self.assertRefused(self.wim.get("/skills"), "administrator", 403)
        self.assertEqual(self.wim.post("/skills/give", {}).status_code, 403)
        answer = self.admin.post("/skills", {"name": "Roof"})
        self.assertRefused(answer, "already a skill", 422)

    def test_giving_again_corrects(self):
        self.give("wim", level=1)
        self.give("wim", level=3, until="2028-01-31")
        own = PersonSkill.objects.get()
        self.assertEqual((own.level, own.valid_until), (3, date(2028, 1, 31)))
        page = self.admin.post(f"/skills/{self.scaffolding.pk}/remove")
        self.assertRefused(page, "people have it", 422)

    def test_who_has_all_of_them(self):
        self.assertEqual(self.who(), ["guest", "rita", "wim"])
        self.need()
        self.need("roof", 1)
        self.assertEqual(self.who(), [])
        self.give("wim", level=2)
        self.give("wim", "roof", level=1)
        self.give("guest", level=1)
        self.give("guest", "roof", level=3)
        self.assertEqual(self.who(), ["wim"])

    def test_still_valid_at_the_end_of_the_task(self):
        self.need()
        self.give("wim", until="2027-05-20")
        self.assertEqual(self.who(), [])
        self.assertRefused(self.give_task(self.wim, "wim"), "only until 2027-05-20", 422)
        self.give("wim", until="2027-05-21")
        self.assertEqual(self.who(), ["wim"])
        later = self.give_task(self.wim, "wim", due="2027-05-24")
        self.assertRefused(later, "only until 2027-05-21", 422)
        self.assertEqual(self.give_task(self.wim, "wim").status_code, 302)

    def test_a_later_end_warns(self):
        self.need()
        self.give("wim", until="2027-05-21")
        self.give_task(self.wim, "wim")
        answer = self.give_task(self.wim, "wim", due="2027-05-24")
        self.assertEqual(answer.status_code, 302, self.error(answer))
        self.assertContains(self.wim.get(answer.url), 'data-testid="warning"')

    def test_only_a_manager_with_a_reason(self):
        self.need()
        self.assertNotContains(self.wim.get(f"/t/{self.task.pk}"), "skill-reason")
        answer = self.give_task(self.wim, "guest", skill_reason="I want it")
        self.assertRefused(answer, "Only a manager", 422)
        self.task.refresh_from_db()
        self.assertIsNone(self.task.assignee)

        self.join(self.hall, "wim", "manager")
        self.assertContains(self.wim.get(f"/t/{self.task.pk}"), 'data-testid="skill-reason"')
        self.assertRefused(self.give_task(self.wim, "guest"), "give a reason", 422)
        self.assertRefused(self.give_task(self.wim, "guest", skill_reason="  "), "reason", 422)
        answer = self.give_task(self.wim, "guest", skill_reason="Learns it with wim")
        self.assertEqual(answer.status_code, 302, self.error(answer))
        self.assertContains(self.guest.get(f"/t/{self.task.pk}"), "Learns it with wim (missing: ")
        # It isn't asked for again as long as guest has the task.
        self.assertEqual(self.give_task(self.wim, "guest", title="Other").status_code, 302)

    def test_needed_skills_are_in_the_history(self):
        self.assertEqual(self.need(client=self.rita).status_code, 403)
        self.need()
        self.need(level=3)
        self.assertRefused(self.need(level=3), "already", 422)
        needed = self.task.needed_skills.get()
        self.wim.post(f"/t/{self.task.pk}/skills/{needed.pk}/remove")
        changes = [(c.label, c.old, c.new) for c in self.task.changes.all()]
        two, three = "scaffolding (at least 2)", "scaffolding (at least 3)"
        self.assertCountEqual(
            changes,
            [
                ("Needed skills", "", two),
                ("Needed skills", two, three),
                ("Needed skills", three, ""),
            ],
        )

    def test_every_other_way_too(self):
        """The list, the board, taking a task of the team, a step that gives it to somebody"""
        self.need()
        self.join(self.hall, "wim", "manager")
        address, person = f"/t/{self.task.pk}", self.user("guest").pk
        answer = self.wim.post(f"{address}/quick", {"assignee": person})
        self.assertEqual(answer.status_code, 422)
        self.assertRefused(self.wim.post(f"{address}/give/{person}"), "skill is missing", 422)

        team = Team.objects.create(name="masons", lead=self.user("wim"))
        team.people.add(self.user("wim"), self.user("guest"))
        TeamRole.objects.create(project=self.hall, team=team, role="worker")
        self.task.given_to = team
        self.task.save()
        self.assertRefused(self.guest.post(f"{address}/take"), "skill is missing", 422)
        answer = self.wim.post(f"{address}/hand-out", {"hand_to": person})
        self.assertRefused(answer, "skill is missing", 422)

        status = {s.name: s for s in Status.objects.all()}
        Step.objects.create(
            type=TaskType.objects.get(name="Task"),
            old=status["new"],
            new=status["in progress"],
            role="worker",
            give="person",
            give_person=self.user("guest"),
        )
        self.save(self.wim, self.task, assignee=f"team-{team.pk}", status="in progress")
        self.task.refresh_from_db()
        self.assertEqual((self.task.status.name, self.task.team), ("in progress", team))
        self.assertContains(self.wim.get(address), "because a skill is missing")

    def test_a_copy_asks_for_the_same(self):
        self.need()
        answer = self.wim.post(f"/t/{self.task.pk}/copy")
        self.assertContains(self.wim.get(answer.url), "scaffolding (at least 2)")
