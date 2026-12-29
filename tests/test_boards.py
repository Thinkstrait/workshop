"""Boards: columns, cards, dragging, limits, lanes. Run: ./test.sh"""

import re
from html import unescape

from boards.models import Board
from custom.models import Field, TaskType
from projects.models import Membership
from tasks.models import Change, Task

from .test_steps import StepsTest


class BoardsTest(StepsTest):
    def setUp(self):
        super().setUp()
        self.join(self.hall, "rita", "reader")

    def board(self, statuses="new, in progress, done", lanes="none", name="Wall", client=None):
        entries = {"name": name, "statuses": statuses, "lanes": lanes}
        answer = (client or self.boss).post("/p/HALL/boards", entries)
        self.assertRedirects(answer, "/p/HALL/boards", msg_prefix=self.error(answer) or "")
        return Board.objects.get(name=name)

    def address(self, board):
        return f"/p/HALL/boards/{board.pk}" if board else "/p/HALL/stretch-board"

    def drop(self, board, task, status, before=None, lane="", client=None, **more):
        """Like board.js"""
        task = Task.objects.get(pk=task.pk)
        return (client or self.wim).post(
            f"{self.address(board)}/move",
            {
                "number": task.pk, "version": task.version, "status": status, "lane": lane,
                "lanes": board.lanes if board else "none", "before": before.pk if before else "",
            } | more,
        )  # fmt: skip

    def dropped(self, *args, **more):
        answer = self.drop(*args, **more)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return answer

    def add(self, board, title, status, lane="", client=None):
        lanes = board.lanes if board else "none"
        return (client or self.wim).post(
            f"{self.address(board)}/cards",
            {"title": title, "status": status, "lane": lane, "lanes": lanes},
        )

    def limit(self, board, status, limit, client=None):
        entries = {"status": status, "limit": limit}
        return (client or self.boss).post(f"{self.address(board)}/limits", entries)

    def cards(self, board, client=None):
        """{(lane, status): titles}, without lanes {status: titles}"""
        page = (client or self.wim).get(self.address(board)).content.decode()
        found, lane = {}, None
        marks = r'data-lane="([^"]*)"|data-status="([^"]*)"|data-testid="title">(.*?)</a>'
        for lane_name, status, title in re.findall(marks, page):
            if lane_name:
                lane = unescape(lane_name)
            elif status:
                column = found[(lane, status) if lane else status] = []
            else:
                column.append(unescape(title))
        return found


class BoardTest(BoardsTest):
    def test_columns_in_the_order_that_was_typed(self):
        board = self.board("done,new , IN Progress,")
        for title, status in (("A", "new"), ("B", "waiting"), ("C", "done")):
            task = self.new_task(title=title)
            if status != "new":
                self.change(task, status=status)
        self.new_task("ROOF", title="Elsewhere")
        self.assertEqual(self.cards(board), {"done": ["C"], "new": ["A"], "in progress": []})
        self.assertEqual(self.on_page("/p/HALL/boards", "open"), ["Wall"])
        self.assertEqual(self.boss.get("/p/ROOF/boards/1").status_code, 404)

    def test_names_with_commas(self):
        self.status("glued, painted")
        board = self.board("new, glued, painted, done")
        self.assertEqual(list(self.cards(board)), ["new", "glued, painted", "done"])

    def test_refused(self):
        self.board()
        for entries, reason in (
            ({"name": "", "statuses": "new"}, "needs a name"),
            ({"name": "wall", "statuses": "new"}, "already a board"),
            ({"name": "x", "statuses": ""}, "at least one status"),
            ({"name": "x", "statuses": " , "}, "at least one status"),
            ({"name": "x", "statuses": "new, nonsense"}, "no status “nonsense”"),
            ({"name": "x", "statuses": "new, New"}, "twice"),
            ({"name": "x", "statuses": "new", "lanes": "colour"}, "Lanes"),
        ):
            self.refuse(self.boss.post("/p/HALL/boards", entries), reason)
        self.assertEqual(Board.objects.count(), 1)

    def test_change_and_delete(self):
        board = self.board()
        self.limit(board, "new", 2)
        entries = {"name": "Other", "statuses": "done, new", "lanes": "type"}
        address = f"/p/HALL/boards/{board.pk}"
        self.assertRedirects(self.boss.post(f"{address}/edit", entries), "/p/HALL/boards")
        self.assertEqual(
            list(board.columns.values_list("status__name", "limit")), [("done", None), ("new", 2)]
        )
        task = self.new_task()
        self.refuse(self.drop(board, task, "in progress"), "has been changed")
        self.assertEqual(self.wim.post(f"{address}/delete").status_code, 403)
        self.assertRedirects(self.boss.post(f"{address}/delete"), "/p/HALL/boards")
        self.assertTrue(Task.objects.filter(pk=task.pk).exists())

    def test_rights(self):
        board, task = self.board(), self.new_task(title="A")
        entries = {"name": "x", "statuses": "new"}
        self.assertRefused(self.wim.post("/p/HALL/boards", entries), "manager", 403)
        self.assertRefused(self.wim.get(f"/p/HALL/boards/{board.pk}/edit"), "manager", 403)
        self.assertEqual(self.limit(board, "new", 3, self.wim).status_code, 403)
        self.assertEqual(self.drop(board, task, "done", client=self.rita).status_code, 403)
        self.assertEqual(self.add(board, "x", "new", client=self.rita).status_code, 403)
        self.assertEqual(self.cards(board, self.rita)["new"], ["A"])
        address = self.address(board)
        self.assertEqual(self.on_page(address, "add-card", self.rita), [])
        self.assertEqual(self.on_page(address, "save-limit"), [])
        self.assertEqual(len(self.on_page(address, "save-limit", self.boss)), 3)
        self.hall.public = False
        self.hall.save()
        self.assertEqual(self.guest.get(address).status_code, 404)
        self.assertEqual(self.guest.get("/p/HALL/boards").status_code, 404)

    def test_what_a_card_shows(self):
        board, blocker = self.board(), self.new_task(title="First")
        task = self.new_task(title="A & B", assignee=self.user("wim").pk, due="2020-01-31")
        self.linked(blocker, "blocks", task)
        self.wim.post(f"/t/{task.pk}/checks", {"check_text": "x"})
        self.wim.post(f"/t/{task.pk}/checks", {"check_text": "y"})
        self.wim.post(f"/t/{task.pk}/checks/{task.checklist.first().pk}", {"checked": "1"})
        address = self.address(board)
        for testid, text in (
            ("assignee", "wim"), ("due", "2020-01-31"), ("late", "late"),
            ("check-count", "1 of 2"), ("blocked", "blocked"),
        ):  # fmt: skip
            self.assertEqual(self.on_page(address, testid), [text])
        self.assertEqual(self.on_page(address, "number"), [str(blocker.pk), str(task.pk)])
        self.change(blocker, status="done")
        self.assertEqual(self.on_page(address, "blocked"), [])


class DragTest(BoardsTest):
    def setUp(self):
        super().setUp()
        self.wall = self.board()
        self.a, self.b, self.c = (self.new_task(title=title) for title in "ABC")

    def new(self):
        return "".join(self.cards(self.wall)["new"])

    def test_order_within_a_column(self):
        self.assertEqual(self.new(), "ABC")
        version = self.c.version
        self.dropped(self.wall, self.c, "new", before=self.a)
        self.assertEqual(self.new(), "CAB")
        self.dropped(self.wall, self.c, "new", before=self.b)
        self.assertEqual(self.new(), "ACB")
        self.dropped(self.wall, self.a, "new")
        self.assertEqual(self.new(), "CBA")
        self.dropped(self.wall, self.b, "new", before=self.b)  # onto itself
        self.assertEqual(self.new(), "CBA")
        self.new_task(title="D")
        self.assertEqual(self.new(), "CBAD")
        self.assertEqual(self.cards(self.board(name="Two"), self.rita)["new"], list("CBAD"))
        # Nobody's open form is out of date because of that, and nothing is in the history.
        self.assertEqual(Task.objects.get(pk=self.c.pk).version, version)
        self.assertFalse(Change.objects.exists())

    def test_status(self):
        self.dropped(self.wall, self.a, "in progress")
        self.dropped(self.wall, self.b, "in progress", before=self.a)
        self.assertEqual(self.cards(self.wall)["in progress"], ["B", "A"])
        self.dropped(self.wall, self.b, "done")
        self.assertEqual(Task.objects.get(pk=self.b.pk).percent, 100)
        self.change(self.c, status="in progress")
        self.assertEqual(self.cards(self.wall)["in progress"], ["A", "C"])  # comes to the bottom

    def test_steps(self):
        self.step("new", "in progress")
        self.step("in progress", "done", need_comment="on")
        self.refuse(self.drop(self.wall, self.a, "done"), "can't go from “new” to “done”")
        self.is_now(self.a, "new")
        self.dropped(self.wall, self.a, "in progress")
        self.refuse(self.drop(self.wall, self.a, "done"), "needs a comment")
        self.new_task(title="Sub", parent=self.b.pk, type="Defect")
        self.refuse(self.drop(self.wall, self.b, "done", client=self.admin), "Subtasks still open")
        self.assertEqual(self.new(), "BCSub")

    def test_blocked(self):
        self.linked(self.a, "blocks", self.b)
        self.refuse(self.drop(self.wall, self.b, "done"), "blocking it")

    def test_somebody_else_was_quicker(self):
        version = self.a.version
        self.change(self.a, self.boss, status="waiting")
        answer = self.drop(self.wall, self.a, "done", version=version)
        self.refuse(answer, "boss has changed this to “waiting” since you opened the board")
        self.change(self.b, self.boss, status="done")
        self.dropped(self.wall, self.c, "in progress", before=self.b)  # b isn't there any more
        self.assertEqual(self.cards(self.wall)["in progress"], ["C"])
        other = self.new_task("ROOF")
        self.assertEqual(self.drop(self.wall, other, "done").status_code, 404)


class LimitTest(BoardsTest):
    def test_limit(self):
        wall = self.board(lanes="person")
        a, b, c = (self.new_task(title=title) for title in "ABC")
        self.assertRedirects(self.limit(wall, "in progress", "2"), self.address(wall))
        self.dropped(wall, a, "in progress")
        self.dropped(wall, b, "in progress", lane=str(self.user("wim").pk))
        self.refuse(self.drop(wall, c, "in progress"), "is full", "no more than 2")
        self.is_now(c, "new")
        self.refuse(self.add(wall, "D", "in progress"), "is full")
        self.assertFalse(Task.objects.filter(title="D").exists())
        address = self.address(wall)
        self.assertEqual(self.on_page(address, "too-many"), [])
        self.dropped(wall, b, "in progress", before=a)  # it is there already
        self.dropped(self.board(name="No limit"), c, "in progress")
        self.assertEqual(self.on_page(address, "too-many"), ["too many: 3 instead of 2"])
        self.limit(wall, "in progress", "")
        self.assertEqual(self.on_page(address, "too-many"), [])

    def test_refused(self):
        wall = self.board()
        for limit in ("0", "-1", "x", "2.5", "99999999999999999999"):
            self.refuse(self.limit(wall, "new", limit), "The limit must be")
        self.refuse(self.limit(wall, "waiting", "3"), "has been changed")


class LaneTest(BoardsTest):
    def test_persons(self):
        wall, wim = self.board("new, done", lanes="person"), str(self.user("wim").pk)
        a = self.new_task(title="A")
        self.assertEqual(
            [lane for lane, status in self.cards(wall) if status == "done"],
            ["boss", "wim", "nobody"],
        )
        self.assertEqual(self.cards(wall)["nobody", "new"], ["A"])
        self.dropped(wall, a, "done", lane=wim)
        self.assertEqual(self.cards(wall)["wim", "done"], ["A"])
        self.dropped(wall, a, "done")
        self.assertEqual(self.cards(wall)["nobody", "done"], ["A"])
        self.refuse(self.drop(wall, a, "new", lane=str(self.user("rita").pk)), "manager or worker")
        self.is_now(a, "done")  # neither of the two

    def test_both_or_nothing(self):
        wall, wim = self.board("new, done", lanes="person"), str(self.user("wim").pk)
        a = self.new_task(title="A")
        self.step("new", "in progress")
        self.refuse(self.drop(wall, a, "done", lane=wim), "can't go")
        self.assertIsNone(Task.objects.get(pk=a.pk).assignee)
        self.fix("new", "assignee")
        self.step("new", "done")
        self.refuse(self.drop(wall, a, "done", lane=wim), "Assigned to: this can't be changed")
        self.is_now(a, "new")

    def test_step_gives_the_task_away(self):
        wall, wim = self.board("new, done", lanes="person"), str(self.user("wim").pk)
        self.step("new", "done", give_to=self.user("boss").pk)
        a = self.new_task(title="A")
        self.assertIn("has given task", self.notes(self.dropped(wall, a, "done", lane=wim)))
        self.assertEqual(self.cards(wall)["boss", "done"], ["A"])

    def test_priority_and_type(self):
        wall, a = self.board("new", lanes="priority"), self.new_task(title="A")
        self.assertEqual(
            [lane for lane, _ in self.cards(wall)], ["urgent", "high", "normal", "low"]
        )
        self.dropped(wall, a, "new", lane="urgent")
        self.assertEqual(self.cards(wall)["urgent", "new"], ["A"])
        by_type = self.board("new", lanes="type", name="Types")
        self.dropped(by_type, a, "new", lane="Defect")
        self.assertEqual(self.cards(by_type)["Defect", "new"], ["A"])
        self.assertEqual(Task.objects.get(pk=a.pk).type.name, "Defect")
        # A type that the project doesn't use any more only has a lane as long as it has cards.
        self.hall.unused_types.set([Task.objects.get(pk=a.pk).type])
        self.assertIn(("Defect", "new"), self.cards(by_type))
        self.dropped(by_type, a, "new", lane="Task")
        self.assertNotIn(("Defect", "new"), self.cards(by_type))
        self.refuse(self.drop(wall, a, "new", lanes="none"), "has been changed")

    def test_same_names(self):
        wall = self.board("new", lanes="person")
        Membership.objects.filter(user=self.user("rita")).update(role="worker")
        user = self.user("rita")
        user.name = "wim"
        user.save()
        lanes = [lane for lane, _ in self.cards(wall)]
        self.assertEqual(
            lanes, ["boss", "wim (rita@example.org)", "wim (wim@example.org)", "nobody"]
        )


class QuickAddTest(BoardsTest):
    def test_add(self):
        wall = self.board()
        self.new_task(title="A")
        self.assertRedirects(self.add(wall, "  B ", "new"), self.address(wall))
        self.add(wall, "C", "done")
        self.assertEqual(self.cards(wall), {"new": ["A", "B"], "in progress": [], "done": ["C"]})
        self.assertEqual(Task.objects.get(title="C").percent, 100)
        self.refuse(self.add(wall, " ", "new"), "needs a title")

    def test_in_a_lane(self):
        self.add(self.board(lanes="priority"), "A", "in progress", lane="high")
        self.assertEqual(Task.objects.get().priority, "high")
        wim = str(self.user("wim").pk)
        self.add(self.board(lanes="person", name="P"), "B", "new", lane=wim)
        self.assertEqual(Task.objects.get(title="B").assignee.name, "wim")
        self.add(self.board(lanes="type", name="T"), "C", "new", lane="Defect")
        self.assertEqual(Task.objects.get(title="C").type.name, "Defect")

    def test_rules(self):
        wall = self.board()
        self.step("new", "in progress")
        self.refuse(self.add(wall, "A", "done"), "can't go from “new” to “done”")
        self.assertFalse(Task.objects.exists())
        self.assertEqual(self.add(wall, "A", "in progress").status_code, 302)
        Field.objects.create(name="Colour", required=True)
        self.refuse(self.add(wall, "B", "new"), "Colour: this has to be filled in")

    def test_text_of_the_type(self):
        kind = TaskType.objects.first()
        kind.text = "Where?"
        kind.save()
        self.add(self.board(), "A", "new")
        self.assertEqual(Task.objects.get().description, "Where?")
