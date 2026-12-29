"""Documents: folders, versions, checking, rights, the bin. Run: ./test.sh"""

import io
import re
import zipfile
from html import unescape
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile

from documents.models import Document, Download, Folder, Limits, Version
from projects.models import Project

from .test_rules import RuleTest

PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 20
MB = 1024 * 1024


class DocumentTest(RuleTest):
    def setUp(self):
        super().setUp()
        self.mara, self.max = self.sign_up("mara"), self.sign_up("max")
        self.join(self.hall, "mara", "manager")
        self.join(self.hall, "max", "manager")

    def folder(self, name, inside=None, client=None, limited=False, project="HALL"):
        address = f"/p/{project}/documents" + (f"/{inside.pk}" if inside else "") + "/folders"
        entries = {"folder_name": name} | ({"managers_only": "on"} if limited else {})
        answer = (client or self.mara).post(address, entries)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Folder.objects.latest("pk")

    def send(self, name="plan.pdf", content=b"one", folder=None, client=None, **fields):
        address = "/p/HALL/documents" + (f"/{folder.pk}" if folder else "") + "/files"
        entries = {"title": "Plan", "kind": "drawing", "file": SimpleUploadedFile(name, content)}
        return (client or self.wim).post(address, entries | fields)

    def upload(self, *args, **fields):
        answer = self.send(*args, **fields)
        self.assertEqual(answer.status_code, 302, self.error(answer))
        return Document.objects.latest("pk")

    def next(self, document, content, client=None, name="plan.pdf", note=""):
        entries = {"new_file": SimpleUploadedFile(name, content), "note": note}
        return (client or self.wim).post(f"/d/{document.pk}/versions", entries)

    def act(self, document, action, client=None, **fields):
        """Presses a button on the page as it is now."""
        client = client or self.wim
        newest = document.versions.first()
        fields = {"seen": f"{newest.number} {newest.state}"} | fields
        return client.post(f"/d/{document.pk}/{action}", fields)

    def release(self, document):
        for action, client in (("hand-in", self.wim), ("release", self.mara)):
            answer = self.act(document, action, client)
            self.assertEqual(answer.status_code, 302, self.error(answer))

    def edit(self, document, client=None, **fields):
        document = Document.objects.get(pk=document.pk)
        entries = {
            "title": document.title,
            "description": document.description,
            "kind": document.kind,
            "move_to": document.folder_id or "",
            "version": document.edits,
        }
        return (client or self.wim).post(f"/d/{document.pk}", entries | fields)

    def edit_folder(self, folder, client=None, **fields):
        folder = Folder.objects.get(pk=folder.pk)
        entries = {
            "rename": folder.name,
            "move_to": folder.parent_id or "",
            "version": folder.edits,
        } | ({"limited": "on"} if folder.managers_only else {})
        return (client or self.mara).post(f"/p/HALL/documents/{folder.pk}", entries | fields)

    def texts(self, client, address, name):
        """What the elements with this data-testid say"""
        page = client.get(address).content.decode()
        found = re.findall(rf'<(\w+)[^>]*data-testid="{name}"[^>]*>(.*?)</\1>', page, re.DOTALL)
        return [" ".join(unescape(re.sub("<[^>]+>", " ", text)).split()) for _, text in found]

    def found(self, client, text):
        return self.texts(client, f"/p/HALL/find-document?search={text}", "open")

    def content(self, answer):
        return b"".join(answer.streaming_content)

    def zip(self, client, folder=None):
        way = f"/p/HALL/documents/{folder.pk}/zip" if folder else "/p/HALL/documents.zip"
        return zipfile.ZipFile(io.BytesIO(self.content(client.get(way))))


class VersionTest(DocumentTest):
    def test_versions_stay(self):
        document = self.upload(content=b"one")
        self.assertRedirects(
            self.next(document, b"two", self.mara, note="Door"), f"/d/{document.pk}"
        )
        rows = self.texts(self.wim, f"/d/{document.pk}", "version-row")
        self.assertEqual([row[0] for row in rows], ["2", "1"])
        self.assertIn("mara", rows[0])
        self.assertIn("Door", rows[0])
        answer = self.wim.get(f"/d/{document.pk}/versions/1")
        self.assertEqual(self.content(answer), b"one")
        self.assertIn('filename="plan.pdf"', answer["Content-Disposition"])
        self.assertTrue(answer["Content-Disposition"].startswith("attachment"))

    def test_same_file_again_is_refused(self):
        document = self.upload(content=b"one")
        self.assertRefused(
            self.next(document, b"one", name="other.pdf"), "same file as version 1", 422
        )
        self.next(document, b"two")
        self.assertRefused(self.next(document, b"one"), "same file as version 1", 422)
        self.assertEqual(document.versions.count(), 2)

    def test_hint_names_only_what_the_person_sees(self):
        secret = self.folder("Secret", limited=True)
        plans = self.folder("Plans")
        self.upload(content=b"x", folder=secret, client=self.mara, title="Hidden offer")
        document = self.upload(content=b"x", title="Open")
        self.assertEqual(self.texts(self.wim, f"/d/{document.pk}", "hint"), [])
        self.assertIn("Hidden offer", self.texts(self.mara, f"/d/{document.pk}", "hint")[0])
        third = self.upload(content=b"x", folder=plans, title="Third")
        self.assertIn("“Open”", self.wim.get("/p/HALL/documents").content.decode())
        self.assertIn(
            "Third (version 1, in Plans)", self.texts(self.wim, f"/d/{document.pk}", "hint")[0]
        )
        self.wim.post(f"/d/{third.pk}/delete")
        self.assertEqual(self.texts(self.wim, f"/d/{document.pk}", "hint"), [])

    def test_nothing_stays_on_the_disk_when_it_is_undone(self):
        before = (
            set(Path(settings.MEDIA_ROOT).iterdir())
            if Path(settings.MEDIA_ROOT).exists()
            else set()
        )
        broken = patch("documents.models.Content.objects.create", side_effect=RuntimeError)
        with broken, self.assertLogs("django.request"), self.assertRaises(RuntimeError):
            self.send("a.txt", b"text")
        self.assertEqual(set(Path(settings.MEDIA_ROOT).iterdir()), before)
        self.assertFalse(Document.objects.exists())

    def test_what_has_to_be_entered(self):
        self.assertRefused(self.send(title=" "), "needs a title", 422)
        self.assertRefused(self.send(kind="cat"), "", 422)
        self.assertRefused(
            self.wim.post("/p/HALL/documents/files", {"title": "x", "kind": "offer"}),
            "Choose a file",
            422,
        )

    def test_picture(self):
        photo = self.upload("photo.png", PNG, kind="photo")
        page = self.wim.get(f"/d/{photo.pk}").content.decode()
        address = re.search(r'data-testid="picture" src="([^"]+)"', page)[1]
        answer = self.wim.get(address)
        self.assertEqual((self.content(answer), answer["Content-Type"]), (PNG, "image/png"))
        self.assertIn("sandbox", answer["Content-Security-Policy"])
        self.assertEqual(self.rita.get(address).status_code, 404)
        self.assertFalse(Download.objects.exists())
        fake = self.upload("photo.png", b"<script>", kind="photo")
        self.assertNotContains(self.wim.get(f"/d/{fake.pk}"), 'data-testid="picture"')
        self.assertEqual(self.wim.get(f"/d/{fake.pk}/versions/1/picture").status_code, 404)

    def test_downloads_are_for_managers(self):
        document = self.upload(content=b"one")
        self.release(document)
        self.next(document, b"two")
        self.content(self.rita.get(f"/d/{document.pk}/versions/1"))
        self.content(self.wim.get(f"/d/{document.pk}/versions/2"))
        self.zip(self.wim)
        rows = self.texts(self.mara, f"/d/{document.pk}", "download-row")
        self.assertEqual(len(rows), 3)
        self.assertRegex(rows[0], "wim Version 2.*ZIP")
        self.assertRegex(rows[2], "rita Version 1")
        for client in (self.wim, self.rita):
            self.assertNotContains(client.get(f"/d/{document.pk}"), "download-row")


class LimitTest(DocumentTest):
    def test_limits(self):
        self.assertRefused(self.mara.get("/limits"), "administrator", 403)
        page = self.admin.get("/limits").content.decode()
        self.assertRegex(page, r'name="file_limit" value="20"')
        too_large = self.send(content=b"x" * (20 * MB + 1))
        self.assertRefused(too_large, "the limit for a file is 20 megabytes", 422)
        entries = {"file_limit": "0.5", "project_limit": "1.2"}
        self.assertRedirects(self.admin.post("/limits", entries), "/limits")
        self.assertRefused(self.send(content=b"x" * (MB // 2 + 1)), "a file is 0.5 mega", 422)
        document = self.upload(content=b"x" * (MB // 2))
        self.next(document, b"y" * (MB // 2))
        self.assertEqual(self.texts(self.wim, "/p/HALL/documents", "space-used"), ["1.00"])
        for answer in (self.send(content=b"z" * (MB // 4)), self.next(document, b"z" * (MB // 4))):
            self.assertRefused(answer, "of a project is 1.2 megabytes, of which 1.00 are used", 422)
        # In the bin it still needs the space.
        self.wim.post(f"/d/{document.pk}/delete")
        self.assertEqual(self.texts(self.wim, "/p/HALL/documents", "space-used"), ["1.00"])
        files = [Path(version.file.path) for version in Version.objects.all()]
        with self.captureOnCommitCallbacks(execute=True):
            self.mara.post(f"/p/HALL/bin/document/{document.pk}/delete-for-good")
        self.assertEqual(self.texts(self.wim, "/p/HALL/documents", "space-used"), ["0.00"])
        self.assertFalse(any(file.exists() for file in files))

    def test_entries_that_make_no_sense(self):
        for entry in ("", "-1", "many"):
            answer = self.admin.post("/limits", {"file_limit": entry, "project_limit": "5"})
            self.assertEqual(answer.status_code, 422)
        self.assertFalse(Limits.objects.exists())


class ReservationTest(DocumentTest):
    def test_nobody_else_changes_it(self):
        plans = self.folder("Plans")
        document = self.upload(folder=plans)
        task = self.new_task()
        self.act(document, "reserve")
        for client in (self.wim, self.mara):
            self.assertEqual(self.texts(client, f"/d/{document.pk}", "reserved-by"), ["wim"])
            self.assertEqual(
                self.texts(client, f"/p/HALL/documents/{plans.pk}", "reserved-by"), ["wim"]
            )
        for answer in (
            self.next(document, b"two", self.mara),
            self.edit(document, self.mara, title="Mine"),
            self.act(document, "reserve", self.mara),
            self.act(document, "hand-in", self.mara),
            self.act(document, "delete", self.mara),
            self.act(document, "tasks", self.mara, task_number=task.pk),
            self.mara.post(f"/p/HALL/documents/{plans.pk}/delete"),
        ):
            self.assertRefused(answer, "reserved by wim", 422)
        document.refresh_from_db()
        self.assertEqual((document.title, document.deleted_at), ("Plan", None))
        self.assertEqual(self.next(document, b"two").status_code, 302)
        self.assertEqual(self.act(document, "hand-in").status_code, 302)
        self.assertRefused(self.act(document, "release", self.mara), "reserved by wim", 422)
        self.act(document, "give-back")
        self.assertEqual(self.act(document, "release", self.mara).status_code, 302)

    def test_only_a_manager_takes_it_away(self):
        self.join(self.hall, "guest", "worker")
        document = self.upload()
        self.assertEqual(self.act(document, "reserve", self.rita).status_code, 404)
        self.act(document, "reserve")
        self.assertRefused(self.act(document, "give-back", self.guest), "manager", 403)
        self.assertEqual(self.act(document, "give-back", self.mara).status_code, 302)
        self.assertEqual(self.next(document, b"two", self.guest).status_code, 302)


class CheckingTest(DocumentTest):
    def state(self, document, client=None):
        return self.texts(client or self.wim, f"/d/{document.pk}", "state")

    def test_the_way_of_a_drawing(self):
        document = self.upload()
        self.assertEqual(self.state(document), ["draft"])
        self.assertRefused(self.act(document, "release", self.mara), "handed in for checking", 422)
        self.act(document, "hand-in")
        self.assertEqual(self.state(document), ["being checked"])
        self.assertRefused(self.act(document, "release"), "manager", 403)
        self.assertRefused(self.act(document, "send-back", self.mara, reason=" "), "reason", 422)
        self.act(document, "send-back", self.mara, reason="No scale")
        self.assertEqual(self.state(document), ["draft"])
        self.assertContains(self.wim.get(f"/d/{document.pk}"), "No scale")
        self.release(document)
        self.assertEqual(self.state(document), ["released"])
        self.assertRefused(self.act(document, "hand-in"), "Only a draft", 422)

        self.next(document, b"two", name="new.pdf")
        self.assertEqual(self.state(document), ["draft"])
        self.assertEqual(self.texts(self.wim, f"/d/{document.pk}", "valid-version"), ["plan.pdf"])
        self.release(document)
        self.assertEqual(self.texts(self.wim, f"/d/{document.pk}", "valid-version"), ["new.pdf"])

    def test_nobody_judges_the_own_version(self):
        document = self.upload(client=self.mara)
        self.act(document, "hand-in", self.mara)
        for action in ("release", "send-back"):
            answer = self.act(document, action, self.mara, reason="x")
            self.assertRefused(answer, "yourself", 422)
        self.next(document, b"two")
        self.act(document, "hand-in", self.mara)  # only who has uploaded this version counts
        self.assertEqual(self.act(document, "release", self.mara).status_code, 302)

    def test_judged_is_what_was_seen(self):
        document = self.upload()
        self.act(document, "hand-in")
        self.next(document, b"two")
        self.act(document, "hand-in")
        answer = self.act(document, "release", self.mara, seen="1 checking")
        self.assertRefused(answer, "newer version", 409)
        self.assertEqual(self.state(document), ["being checked"])

    def test_readers_see_only_what_is_released(self):
        task = self.new_task()
        document = self.upload("a.txt", b"harmless")
        self.act(document, "tasks", task_number=str(task.pk))
        for client in (self.rita, self.guest):  # the guest sees the project because it is public
            self.assertEqual(client.get(f"/d/{document.pk}").status_code, 404)
            self.assertEqual(client.get(f"/d/{document.pk}/versions/1").status_code, 404)
            self.assertEqual(self.texts(client, "/p/HALL/documents", "document-row"), [])
            self.assertEqual(self.texts(client, f"/t/{task.pk}", "document-row"), [])
            self.assertEqual(self.found(client, "harmless"), [])
            self.assertEqual(self.zip(client).namelist(), [])
        self.release(document)
        self.next(document, b"in the works", name="b.txt", note="Unfinished")
        for client in (self.rita, self.guest):
            page = client.get(f"/d/{document.pk}")
            self.assertNotContains(page, "Unfinished")
            self.assertNotContains(page, "b.txt")
            self.assertNotContains(page, "<button data-testid")
            self.assertEqual(self.state(document, client), ["released"])
            self.assertEqual(len(self.texts(client, f"/d/{document.pk}", "version-row")), 1)
            self.assertEqual(client.get(f"/d/{document.pk}/versions/2").status_code, 404)
            self.assertEqual(self.texts(client, "/p/HALL/documents", "state"), ["released"])
            self.assertIn("released", self.texts(client, f"/t/{task.pk}", "document-row")[0])
            self.assertEqual(self.found(client, "harmless"), ["Plan"])
            self.assertEqual(self.found(client, "works"), [])
            self.assertEqual(self.zip(client).namelist(), ["a.txt"])
            self.assertRefused(self.next(document, b"three", client), "workers", 403)
            self.assertRefused(self.send(client=client), "workers", 403)
        self.assertEqual(self.found(self.wim, "harmless"), [])
        self.assertEqual(self.found(self.wim, "works"), ["Plan"])


class FolderTest(DocumentTest):
    def options(self, client, address):
        page = client.get(address).content.decode()
        select = re.search(r'<select name="move_to".*?</select>', page, re.DOTALL)[0]
        return [text for text in re.findall(r"<option[^>]*>(.*?)</option>", select)]

    def test_limited_folder_does_not_exist_for_others(self):
        task = self.new_task()
        secret = self.folder("Secret", limited=True)
        below = self.folder("Below", secret)
        plan = self.upload("s.txt", b"beam", folder=below, client=self.mara, title="Costs")
        self.release_by_max(plan)
        self.act(plan, "tasks", self.mara, task_number=task.pk)
        open_one = self.upload(title="Open", content=b"other")
        for client in (self.wim, self.rita):
            for address in (
                f"/p/HALL/documents/{secret.pk}",
                f"/p/HALL/documents/{below.pk}",
                f"/p/HALL/documents/{below.pk}/zip",
                f"/d/{plan.pk}",
                f"/d/{plan.pk}/versions/1",
            ):
                self.assertEqual(client.get(address).status_code, 404, address)
            self.assertEqual(self.texts(client, "/p/HALL/documents", "folder-row"), [])
            self.assertEqual(self.texts(client, f"/t/{task.pk}", "document-row"), [])
            self.assertEqual(self.found(client, "beam"), [])
            self.assertEqual(self.found(client, "costs"), [])
            self.assertRefused(client.get("/p/HALL/bin"), "manager", 403)
        self.assertEqual(self.send(folder=below).status_code, 404)
        self.assertEqual(self.next(plan, b"x").status_code, 404)
        self.assertNotIn("Below/s.txt", " ".join(self.zip(self.wim).namelist()))
        self.assertRefused(self.edit(open_one, move_to=below.pk), "exist any more", 422)
        self.assertEqual(self.options(self.wim, f"/d/{open_one.pk}"), ["— at the top —"])
        self.assertEqual(self.found(self.mara, "beam"), ["Costs"])
        self.assertEqual(len(self.texts(self.mara, f"/t/{task.pk}", "document-row")), 1)
        self.assertEqual(self.found(self.admin, "beam"), ["Costs"])

    def release_by_max(self, document):
        self.act(document, "hand-in", self.mara)
        self.assertEqual(self.act(document, "release", self.max).status_code, 302)

    def test_only_managers_limit(self):
        answer = self.wim.post(
            "/p/HALL/documents/folders", {"folder_name": "x", "managers_only": "on"}
        )
        self.assertRefused(answer, "manager", 403)
        folder = self.folder("Plans", client=self.wim)
        self.assertEqual(self.edit_folder(folder, self.wim, limited="on").status_code, 302)
        self.assertFalse(Folder.objects.get().managers_only)
        self.edit_folder(folder, limited="on")
        self.assertTrue(Folder.objects.get().managers_only)

    def test_names_and_places(self):
        plans = self.folder("Plans")
        roof = self.folder("Roof", plans)
        self.folder("Roof")
        address = "/p/HALL/documents/folders"
        self.assertRefused(self.wim.post(address, {"folder_name": "roof"}), "already a folder", 422)
        self.assertRefused(self.wim.post(address, {"folder_name": " "}), "needs a name", 422)
        self.assertRefused(self.edit_folder(roof, move_to=""), "already a folder", 422)
        self.assertRefused(self.edit_folder(plans, rename="Roof"), "already a folder", 422)
        for target in (plans, roof):
            self.assertRefused(self.edit_folder(plans, move_to=target.pk), "into itself", 422)
        document = self.upload(folder=plans)
        self.assertEqual(
            self.options(self.wim, f"/d/{document.pk}"),
            ["— at the top —", "Plans", "Plans / Roof", "Roof"],
        )
        self.assertEqual(
            self.options(self.wim, f"/p/HALL/documents/{plans.pk}"), ["— at the top —", "Roof"]
        )
        self.assertRedirects(self.edit(document, move_to=roof.pk, title="New"), f"/d/{document.pk}")
        self.assertEqual(self.texts(self.wim, f"/p/HALL/documents/{roof.pk}", "open"), ["New"])
        self.assertRedirects(
            self.edit_folder(roof, self.wim, rename="Top roof", move_to=""),
            f"/p/HALL/documents/{roof.pk}",
        )

    def test_no_lost_changes(self):
        document, folder = self.upload(), self.folder("Plans")
        self.edit(document, title="First")
        answer = self.edit(document, self.mara, title="Second", version=1)
        self.assertRefused(answer, "somebody else", 409)
        self.assertContains(answer, "Second", status_code=409)  # to be copied
        self.edit_folder(folder, rename="First")
        self.assertRefused(self.edit_folder(folder, rename="x", version=1), "somebody else", 409)
        document.refresh_from_db()
        self.assertEqual(document.title, "First")

    def test_zip(self):
        plans = self.folder("Plans")
        roof = self.folder("Roof: 1/2", plans)
        self.folder("Empty", plans)
        self.upload("a.pdf", b"one", folder=plans)
        two = self.upload("A.pdf", b"two", folder=plans)
        self.next(two, b"two, newer", name="A.pdf")
        self.upload("Dächer.txt", b"three", folder=roof)
        self.upload("top.pdf", b"four")
        archive = self.zip(self.wim, plans)
        self.assertIsNone(archive.testzip())
        contents = {name: archive.read(name) for name in archive.namelist() if name[-1] != "/"}
        self.assertEqual(
            contents,
            {"a.pdf": b"one", "A (2).pdf": b"two, newer", "Roof- 1-2/Dächer.txt": b"three"},
        )
        self.assertIn("Empty/", archive.namelist())
        self.assertIn("Plans/Roof- 1-2/Dächer.txt", self.zip(self.wim).namelist())


class BinTest(DocumentTest):
    def rows(self):
        return self.texts(self.mara, "/p/HALL/bin", "bin-row")

    def from_bin(self, thing, action="bring-back", client=None):
        what = type(thing).__name__.lower()
        return (client or self.mara).post(f"/p/HALL/bin/{what}/{thing.pk}/{action}")

    def throw(self, thing, client=None):
        address = (
            f"/d/{thing.pk}" if isinstance(thing, Document) else f"/p/HALL/documents/{thing.pk}"
        )
        answer = (client or self.wim).post(f"{address}/delete")
        self.assertEqual(answer.status_code, 302, self.error(answer))

    def test_folder_with_everything_in_it(self):
        plans = self.folder("Plans")
        roof = self.folder("Roof", plans)
        document = self.upload("a.txt", b"beam", folder=roof)
        self.throw(plans)
        self.assertEqual(self.wim.get(f"/d/{document.pk}").status_code, 404)
        self.assertEqual(self.wim.get(f"/p/HALL/documents/{roof.pk}").status_code, 404)
        self.assertEqual(self.found(self.wim, "beam"), [])
        self.assertEqual(len(self.rows()), 1)
        self.assertIn("1 document", self.rows()[0])
        self.assertRefused(self.from_bin(plans, client=self.wim), "manager", 403)
        self.from_bin(plans)
        self.assertEqual(self.found(self.wim, "beam"), ["Plan"])
        self.assertEqual(self.rows(), [])

    def test_back_at_the_top_when_the_folder_is_gone(self):
        plans = self.folder("Plans")
        roof = self.folder("Roof", plans)
        document, other = self.upload(folder=roof), self.upload(folder=roof, title="Other")
        self.throw(document)
        self.from_bin(document)
        self.assertEqual(Document.objects.get(pk=document.pk).folder, roof)
        self.throw(document)
        self.throw(roof)
        self.throw(plans)
        self.from_bin(document)
        self.assertIsNone(Document.objects.get(pk=document.pk).folder)
        self.from_bin(roof)
        self.assertIsNone(Folder.objects.get(pk=roof.pk).parent)
        self.assertEqual(Document.objects.get(pk=other.pk).folder, roof)

    def test_what_was_thrown_away_before_stays_when_the_folder_goes_for_good(self):
        plans = self.folder("Plans")
        roof = self.folder("Roof", plans)
        own, below, along = (self.upload(folder=f) for f in (plans, roof, plans))
        self.throw(own)
        self.throw(roof)
        self.throw(plans)
        self.assertEqual(self.from_bin(plans, "delete-for-good").status_code, 302)
        self.assertEqual(set(Document.objects.all()), {own, below})
        self.assertFalse(Document.objects.filter(pk=along.pk).exists())
        self.assertEqual(len(self.rows()), 2)
        self.from_bin(own)
        self.from_bin(roof)
        self.assertEqual(self.texts(self.wim, "/p/HALL/documents", "open"), ["Roof", "Plan"])

    def test_what_was_only_for_managers_stays_so(self):
        for for_good in (False, True):
            secret = self.folder("Secret", limited=True)
            below = self.folder("Below", secret)
            offer = self.upload(folder=below, client=self.mara, title=f"Offer {for_good}")
            for thing in (offer, below, secret):
                self.throw(thing, self.mara)
            if for_good:
                self.from_bin(secret, "delete-for-good")
                self.from_bin(below, "delete-for-good")
            self.from_bin(offer)
            if not for_good:
                self.from_bin(below)
                self.assertEqual(self.wim.get(f"/p/HALL/documents/{below.pk}").status_code, 404)
                self.throw(below, self.mara)
            self.assertEqual(self.wim.get(f"/d/{offer.pk}").status_code, 404)
            self.assertEqual(self.found(self.wim, f"offer {for_good}"), [])
            self.assertEqual(self.edit(offer, self.mara, still_limited="on").status_code, 302)
            self.assertEqual(self.wim.get(f"/d/{offer.pk}").status_code, 404)
            self.edit(offer, self.mara)  # without the tick
            self.assertEqual(self.wim.get(f"/d/{offer.pk}").status_code, 200)

    def test_name_that_is_taken_by_now(self):
        first = self.folder("Plans")
        self.throw(first)
        self.folder("Plans")
        self.from_bin(first)
        self.assertEqual(self.texts(self.wim, "/p/HALL/documents", "open"), ["Plans", "Plans (2)"])

    def test_workers_do_not_delete_what_they_do_not_see(self):
        plans = self.folder("Plans")
        self.folder("Secret", plans, limited=True)
        answer = self.wim.post(f"/p/HALL/documents/{plans.pk}/delete")
        self.assertRefused(answer, "by a manager", 422)

    def test_bins_are_separate(self):
        document = self.upload()
        self.throw(document)
        self.join(self.roof, "mara", "manager")
        answer = self.mara.post(f"/p/ROOF/bin/document/{document.pk}/bring-back")
        self.assertEqual(answer.status_code, 404)


class LinkTest(DocumentTest):
    def test_both_show_each_other(self):
        first, second = self.new_task(title="Gutter"), self.new_task(title="Beam")
        document, other = self.upload(), self.upload(title="Photo", content=b"p")
        for task in (first, second):
            self.assertEqual(
                self.act(document, "tasks", task_number=f"#{task.pk}").status_code, 302
            )
        self.act(other, "tasks", task_number=first.pk)
        self.assertEqual(self.texts(self.wim, f"/t/{first.pk}", "open"), ["Photo", "Plan"])
        self.assertEqual(self.texts(self.wim, f"/t/{first.pk}", "state"), ["draft", "draft"])
        self.assertEqual(len(self.texts(self.wim, f"/d/{document.pk}", "task-row")), 2)
        self.release(document)
        self.assertEqual(self.texts(self.wim, f"/t/{second.pk}", "valid-version"), ["plan.pdf"])
        self.wim.post(f"/d/{document.pk}/tasks/{second.pk}/remove")
        self.assertEqual(self.texts(self.wim, f"/t/{second.pk}", "document-row"), [])
        self.mara.post(f"/t/{first.pk}/delete")
        self.assertEqual(self.texts(self.wim, f"/d/{document.pk}", "task-row"), [])

    def test_hidden_tasks(self):
        hidden = self.new_task("ROOF", title="Hidden beam")
        document = self.upload()
        for number in (hidden.pk, 999, "x"):
            answer = self.act(document, "tasks", self.mara, task_number=number)
            self.assertRefused(answer, "There is no task", 422)
        self.act(document, "tasks", task_number=hidden.pk)
        self.assertEqual(len(self.texts(self.wim, f"/d/{document.pk}", "task-row")), 1)
        self.assertEqual(self.texts(self.mara, f"/d/{document.pk}", "task-row"), [])
        Project.objects.filter(key="HALL").update(public=False)
        self.join(self.roof, "guest", "worker")
        self.assertEqual(self.guest.get(f"/d/{document.pk}").status_code, 404)
        self.assertEqual(self.texts(self.guest, f"/t/{hidden.pk}", "document-row"), [])


class FindTest(DocumentTest):
    def test_words(self):
        self.upload("Süd-Dach.pdf", b"%PDF", title="Roof plan", description="With gutter")
        self.upload("list.csv", "Träger;12\n100%_x".encode("cp1252"), title="Material")
        self.upload("notes.md", "Straße".encode("utf-16"), title="Notes")
        self.upload("binary.pdf", b"gutter inside", title="Binary")
        for text, titles in (
            ("ROOF gutter", ["Roof plan"]),
            ("süd-DACH", ["Roof plan"]),
            ("TRÄGER", ["Material"]),
            ("list 12", ["Material"]),
            ("100%25_", ["Material"]),
            ("strasse", ["Notes"]),
            ("plan träger", []),
        ):
            self.assertEqual(self.found(self.wim, text), titles, text)

    def test_only_the_newest_version_counts(self):
        document = self.upload("old.txt", b"wood")
        self.next(document, b"steel", name="new.txt")
        for text, titles in (("wood", []), ("old", []), ("steel", ["Plan"]), ("new", ["Plan"])):
            self.assertEqual(self.found(self.wim, text), titles, text)


class OldUserTest(DocumentTest):
    def test_who_lost_the_role_can_give_back(self):
        document = self.upload()
        self.release(document)
        self.act(document, "reserve")
        self.join(self.hall, "wim", "reader")
        self.assertContains(self.wim.get(f"/d/{document.pk}"), "give-back")
        self.assertEqual(self.act(document, "give-back").status_code, 302)
        self.assertIsNone(Document.objects.get().reserved_by)
