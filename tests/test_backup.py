"""A backup of a server that runs, brought in on an empty one. Run: ./test.sh tests.test_backup

Two real servers with several processes, because that is where it could go wrong."""

import io
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from html import unescape
from http.cookiejar import CookieJar
from pathlib import Path

from people.second_step import code_at

HERE = Path(__file__).resolve().parent.parent
PASSWORD = "long enough"


class Server:
    def __init__(self, folder):
        self.folder = Path(folder)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        env = os.environ | {"DATA_DIR": str(folder), "DJANGO_SETTINGS_MODULE": "workshop.settings"}
        subprocess.run(
            [sys.executable, "manage.py", "migrate", "-v0"], cwd=HERE, env=env, check=True
        )
        command = [sys.executable, "-m", "gunicorn", "workshop.wsgi", "--workers", "3"]
        command += ["--threads", "4", "--bind", f"127.0.0.1:{self.port}", "--log-level", "warning"]
        self.process = subprocess.Popen(command, cwd=HERE, env=env)
        for _ in range(200):
            try:
                urllib.request.urlopen(self.address("/login"), timeout=5).close()
                return
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("The server doesn't start.")

    def address(self, path):
        return f"http://127.0.0.1:{self.port}{path}"

    def stop(self):
        self.process.terminate()
        self.process.wait(20)


class Browser:
    def __init__(self, server):
        self.server, self.jar = server, CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def get(self, path):
        with self.opener.open(self.server.address(path), timeout=60) as answer:
            self.at = answer.url.partition(str(self.server.port))[2]
            return answer.read()

    def post(self, path, page="/login", file=None, **fields):
        """Returns the text of the page that comes then. file: (name of the field, name, content)"""
        self.get(page)
        token = next(cookie.value for cookie in self.jar if cookie.name == "csrftoken")
        border, parts = "xxborderxx", []
        for name, value in (fields | {"csrfmiddlewaretoken": token}).items():
            parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}'.encode())
        if file:
            field, name, content = file
            head = f'Content-Disposition: form-data; name="{field}"; filename="{name}"\r\n'
            parts.append(f"{head}Content-Type: application/octet-stream\r\n\r\n".encode() + content)
        body = b"".join(f"--{border}\r\n".encode() + part + b"\r\n" for part in parts)
        request = urllib.request.Request(
            self.server.address(path),
            body + f"--{border}--\r\n".encode(),
            {"Content-Type": f"multipart/form-data; boundary={border}"},
        )
        try:
            answer = self.opener.open(request, timeout=60)
        except urllib.error.HTTPError as refused:
            answer = refused
        with answer:
            self.status, self.at = answer.status, answer.url.partition(str(self.server.port))[2]
            return unescape(answer.read().decode())


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.folders = [tempfile.mkdtemp(prefix="workshop-backup-") for _ in range(2)]
        for folder in self.folders:
            self.addCleanup(shutil.rmtree, folder)

    def start(self, folder):
        server = Server(folder)
        self.addCleanup(server.stop)
        return server

    def sign_up(self, server, name):
        browser = Browser(server)
        browser.post("/signup", name=name, email=f"{name}@example.org", password=PASSWORD)
        self.assertEqual(browser.at, "/projects")
        return browser

    def in_files(self, server):
        return {
            path.name: path.read_bytes()
            for path in (server.folder / "files").rglob("*")
            if path.is_file()
        }

    def test_there_and_back(self):
        old = self.start(self.folders[0])
        admin = self.sign_up(old, "admin")
        wim = self.sign_up(old, "wim")
        admin.post("/new-project", page="/new-project", key="HALL", name="Town hall")
        self.assertEqual(admin.at, "/p/HALL")
        admin.post("/p/HALL/members", email="wim@example.org", role="worker")
        page = admin.post("/keys", page="/keys", name="Script")
        key = re.search(r'data-testid="new-key">([^<]+)<', page)[1]
        self.second_step(admin)

        # People go on working while it is made: every task gets its file.
        stop, made = threading.Event(), []

        def work():
            while not stop.is_set():
                wim.post(
                    "/p/HALL/new-task", title=f"Task {len(made)}", type="Task", priority="normal",
                    page="/projects",
                )  # fmt: skip
                number = wim.at.removeprefix("/t/")
                wim.post(f"/t/{number}/files", file=("file", "plan.txt", f"plan {number}".encode()))
                made.append(number)

        worker = threading.Thread(target=work)
        worker.start()
        try:
            while len(made) < 3:
                time.sleep(0.05)
            backup = [admin.get("/backup/file") for _ in range(3)][-1]
        finally:
            stop.set()
            worker.join()
        self.assertEqual(admin.post("/protocol/check").count('data-testid="protocol-result"'), 1)
        self.fits_together(backup)

        new = self.start(self.folders[1])
        stranger = Browser(new)
        self.assertIn(b'data-testid="bring-in"', stranger.get("/signup"))
        for wrong in (b"nothing", backup[: len(backup) // 2], self.without(backup, "secret_key")):
            page = stranger.post("/signup/bring-in", file=("backup", "b.zip", wrong))
            self.assertEqual(stranger.status, 422)
            self.assertIn("This isn't a complete backup of Workshop.", page)
        self.assertEqual(self.in_files(new), {})
        page = stranger.post("/signup/bring-in", file=("backup", "b.zip", backup))
        self.assertEqual((stranger.status, stranger.at), (200, "/login"), page[-3000:])
        self.assertIn("Everything is as it was", page)
        self.assertNotIn(b'data-testid="bring-in"', stranger.get("/signup"))

        again = Browser(new)
        for _ in range(4):  # whichever process answers
            again.post("/login", email="wim@example.org", password=PASSWORD)
            self.assertEqual(again.at, "/my-tasks")
        self.assertIn(b"plan.txt", again.get("/t/1"))
        found = re.search(rb'href="(/t/1/files/\d+[^"]*)"', again.get("/t/1"))
        self.assertEqual(again.get(found[1].decode()), b"plan 1")
        # The second step and its spare codes are as before.
        boss = Browser(new)
        boss.post("/login", email="admin@example.org", password=PASSWORD)
        self.assertEqual(boss.at, "/login/code")
        boss.post("/login/code", page="/login/code", code=self.spare)
        self.assertEqual(boss.at, "/my-tasks")
        page = boss.post("/protocol/check")
        self.assertRegex(page, r'data-testid="protocol-result"[^>]*>\s*right\s*<')
        self.assertIn(b"Brought in the backup of", boss.get("/protocol"))
        request = urllib.request.Request(new.address("/api/projects"))
        request.add_header("Authorization", f"Bearer {key}")
        with urllib.request.urlopen(request) as answer:
            self.assertIn(b"HALL", answer.read())
        self.assertEqual(list((new.folder / "uploads").iterdir()), [])
        # Now somebody has an account here.
        stranger.post("/signup/bring-in", file=("backup", "b.zip", backup))
        self.assertEqual(stranger.at, "/signup")

    def second_step(self, browser):
        page = browser.post("/security/second-step", page="/security")
        secret = re.search(r'data-testid="secret"[^>]*>([^<]+)<', page)[1].replace(" ", "")
        code = code_at(secret, int(time.time() // 30))
        page = browser.post("/security/second-step", page="/security/second-step", code=code)
        self.spare = re.search(r'data-testid="spare-code"[^>]*>([^<]+)<', page)[1]

    def fits_together(self, backup):
        """Each file of the database is there with the right content, and none is too much."""
        with (
            zipfile.ZipFile(io.BytesIO(backup)) as archive,
            tempfile.TemporaryDirectory() as folder,
        ):
            self.assertIsNone(archive.testzip())
            archive.extract("workshop.sqlite3", folder)
            database = sqlite3.connect(Path(folder, "workshop.sqlite3"))
            rows = database.execute("SELECT file, task_id FROM tasks_attachment").fetchall()
            self.assertGreaterEqual(len(rows), 3)
            for name, task in rows:
                self.assertEqual(archive.read(f"files/{name}"), f"plan {task}".encode())
            self.assertEqual(
                database.execute("SELECT COUNT(*) FROM django_session").fetchone(), (0,)
            )
            database.close()

    def without(self, backup, name):
        target = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(backup)) as old, zipfile.ZipFile(target, "w") as new:
            for info in old.infolist():
                if info.filename != name:
                    new.writestr(info, old.read(info))
        return target.getvalue()
