"""Teams: their roles in projects, and tasks that are given to a team"""

import re

from inbox.models import Message
from people.models import Team
from projects.models import Member
from tasks.models import Task

from .test_rules import RuleTest


class TeamsTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.kim = self.sign_up("kim")
        self.masons = self.team("masons", "wim", "guest", "kim")

    def team(self, name, lead, *people):
        answer = self.admin.post("/teams", {"name": name, "lead": self.user(lead).pk})
        self.assertEqual(answer.status_code, 302, self.error(answer))
        team = Team.objects.get(name=name)
        for person in people:
            self.add(team, person)
        return team

    def add(self, team, name):
        self.admin.post(f"/teams/{team.pk}/people", {"person": self.user(name).pk})

    def drop(self, team, name):
        address = f"/teams/{team.pk}/people/{self.user(name).pk}/remove"
        return self.admin.post(address)

    def give_role(self, team, role, project="HALL", client=None):
        entries = {"team": team.pk, "team_role": role}
        return (client or self.admin).post(f"/p/{project}/members/teams", entries)

    def role(self, name, project="HALL"):
        found = Member.objects.filter(project__key=project, user__name=name)
        return [member.role for member in found]

    def team_rows(self, client):
        page = client.get("/my-tasks").content.decode()
        return re.findall(r'data-testid="team-task-row">(.*?)</tr>', page, re.DOTALL)


class TeamTest(TeamsTest):
    def test_only_the_administrator_makes_teams(self):
        self.assertRefused(self.wim.get("/teams"), "administrator", 403)
        self.assertRefused(self.wim.post("/teams", {"name": "x"}), "administrator", 403)
        self.assertRefused(self.wim.get(f"/teams/{self.masons.pk}"), "administrator", 403)

    def test_the_lead_belongs_to_it(self):
        names = [person.name for person in self.masons.people.all()]
        self.assertEqual(names, ["guest", "kim", "wim"])
        self.assertRefused(self.drop(self.masons, "wim"), "is the lead", 422)
        self.admin.post(
            f"/teams/{self.masons.pk}", {"name": "masons", "lead": self.user("rita").pk}
        )
        self.assertEqual(self.drop(self.masons, "wim").status_code, 302)
        names = [person.name for person in self.masons.people.all()]
        self.assertEqual(names, ["guest", "kim", "rita"])

    def test_a_name_is_used_once(self):
        entries = {"name": "Masons", "lead": self.user("wim").pk}
        self.assertRefused(self.admin.post("/teams", entries), "already a team", 422)

    def test_a_person_can_be_in_several(self):
        self.team("painters", "kim", "wim")
        self.assertEqual(self.user("wim").teams.count(), 2)

    def test_everybody_has_the_role_until_they_leave(self):
        self.assertEqual(self.guest.get("/p/ROOF").status_code, 404)
        self.give_role(self.masons, "worker", "ROOF")
        self.assertEqual(self.guest.get("/p/ROOF").status_code, 200)
        self.new_task("ROOF", self.guest)
        rita, self.lea = self.user("rita"), self.sign_up("lea")
        self.assertEqual(self.lea.get("/p/ROOF").status_code, 404)
        self.add(self.masons, "lea")
        self.assertEqual(self.lea.get("/p/ROOF").status_code, 200)
        self.assertEqual(self.role("lea", "ROOF"), ["worker"])
        self.drop(self.masons, "lea")
        self.assertEqual(self.lea.get("/p/ROOF").status_code, 404)
        self.assertEqual(rita.memberships.count(), 2)

    def test_the_higher_role_counts(self):
        self.add(self.masons, "rita")
        self.give_role(self.masons, "worker")
        self.assertEqual(self.role("rita"), ["worker"])  # as a person only a reader
        self.join(self.hall, "rita", "manager")
        self.assertEqual(self.role("rita"), ["manager"])
        self.give_role(self.masons, "reader")
        self.assertEqual((self.role("rita"), self.role("wim")), (["manager"], ["worker"]))
        painters = self.team("painters", "kim")
        self.give_role(painters, "manager")
        self.assertEqual(self.role("kim"), ["manager"])

    def test_the_team_can_be_taken_out(self):
        self.give_role(self.masons, "worker", "ROOF")
        role = self.roof.team_roles.get()
        address = f"/p/ROOF/members/teams/{role.pk}/remove"
        self.assertEqual(self.wim.post(address).status_code, 403)
        self.admin.post(address)
        self.assertEqual(self.guest.get("/p/ROOF").status_code, 404)

    def test_only_managers_add_teams(self):
        self.assertEqual(self.give_role(self.masons, "worker", client=self.wim).status_code, 403)
        self.join(self.hall, "wim", "manager")
        self.assertRedirects(
            self.give_role(self.masons, "worker", client=self.wim), "/p/HALL/members"
        )

    def test_new_members_are_told_once(self):
        self.give_role(self.masons, "worker")
        found = Message.objects.filter(reason="new-project") or Message.objects.all()
        names = sorted(message.user.name for message in found)
        self.assertEqual(names, ["guest", "kim"])  # wim was one already
        self.add(self.masons, "guest")
        self.assertEqual(Message.objects.count(), len(names))

    def test_a_team_with_tasks_stays(self):
        self.give_role(self.masons, "worker")
        self.new_task(assignee=f"team-{self.masons.pk}")
        address = f"/teams/{self.masons.pk}/delete"
        self.assertRefused(self.admin.post(address), "1 task is given", 422)
        Task.objects.all().delete()
        self.assertRedirects(self.admin.post(address), "/teams")


class TeamTaskTest(TeamsTest):
    def setUp(self):
        super().setUp()
        self.give_role(self.masons, "worker")
        self.task = self.new_task(title="Wall", assignee=f"team-{self.masons.pk}")

    def test_the_task_is_for_everybody_in_the_team(self):
        self.assertEqual((self.task.team, self.task.assignee), (self.masons, None))
        page = self.wim.get(f"/t/{self.task.pk}").content.decode()
        self.assertIn(f'value="team-{self.masons.pk}" selected>Team masons<', page)
        for client in (self.wim, self.guest, self.kim):
            self.assertEqual(len(self.team_rows(client)), 1)
        self.assertEqual(self.team_rows(self.rita), [])
        self.assertIn("hand-to", self.team_rows(self.wim)[0])
        self.assertNotIn("hand-to", self.team_rows(self.kim)[0])

    def test_one_of_them_takes_it(self):
        address = f"/t/{self.task.pk}/take"
        self.assertEqual(self.rita.post(address).status_code, 403)
        self.assertRedirects(self.kim.post(address, {"version": self.task.version}), "/my-tasks")
        self.task.refresh_from_db()
        self.assertEqual((self.task.team, self.task.assignee), (None, self.user("kim")))
        self.assertEqual(self.titles(self.kim, "/my-tasks"), ["Wall"])
        self.assertEqual(self.team_rows(self.guest), [])
        change = self.task.changes.first()
        self.assertEqual((change.old, change.new), ("Team masons", "kim"))
        answer = self.guest.post(address, {"version": self.task.version - 1})
        self.assertRefused(answer, "kim has changed this", 422)

    def test_the_lead_hands_it_out(self):
        address, version = f"/t/{self.task.pk}/hand-out", self.task.version
        entries = {"hand_to": self.user("guest").pk, "version": version}
        self.assertEqual(self.kim.post(address, entries).status_code, 403)
        outside = {"hand_to": self.user("rita").pk, "version": version}
        self.assertRefused(self.wim.post(address, outside), "Choose somebody", 422)
        self.assertRedirects(self.wim.post(address, entries), "/my-tasks")
        self.task.refresh_from_db()
        self.assertEqual(self.task.assignee, self.user("guest"))
        self.assertTrue(Message.objects.filter(user=self.user("guest"), task=self.task).exists())

    def test_only_teams_that_can_work_there(self):
        task = self.new_task("ROOF")
        answer = self.save(self.wim, task, assignee=f"team-{self.masons.pk}")
        self.assertRefused(answer, "can only be given to", 422)

    def test_lists_and_quick_change(self):
        task = self.new_task(title="Floor")
        key = f"team-{self.masons.pk}"
        answer = self.wim.post(f"/t/{task.pk}/quick", {"assignee": key, "version": task.version})
        self.assertEqual(answer.status_code, 204, answer.content)
        for address in ("/p/HALL/tasks", "/p/HALL/timeline", "/p/HALL/boards", "/tasks.csv"):
            page = self.wim.get(address).content.decode()
            self.assertIn("masons" if address != "/p/HALL/boards" else "Town", page, address)
        page = self.wim.get("/p/HALL/tasks?group=assignee").content.decode()
        self.assertIn("Team masons", page)
