"""Bringing in a copy of everything (see backups.taking) as long as nobody has an account here."""

import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.db.migrations.loader import MigrationLoader

from people.models import User
from protocol.book import note
from protocol.models import Kind as Entry
from tasks.services import Refused
from workshop.middleware import read_secret_again
from workshop.says import say

from .taking import ABOUT, DATABASE, FORMAT, PROTOCOL, SECRET

# Everything that can be in the file. So nothing in it leads out of the folder where it is unpacked.
NAME = re.compile(r"(files|usage)(/[\w.-]*\w[\w.-]*)+|[a-z0-9_.]+", re.ASCII)
NEEDED = {ABOUT, DATABASE, SECRET, PROTOCOL}


def bring_in(upload):
    """Raises Refused if it isn't possible; then everything is as before."""
    folder = Path(tempfile.mkdtemp(prefix="bring-", dir=settings.UPLOAD_DIR))
    try:
        made_at = _unpack(upload, folder)
        _check_database(folder / DATABASE)
        _make_new(folder)
        _put_in_place(folder)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    read_secret_again()
    with transaction.atomic():
        note(Entry.SETTINGS, None, say("Brought in the backup of {moment}", moment=made_at))


def _refused(message=None):
    return Refused((None, message or say("This isn't a complete backup of Workshop.")))


def _unpack(upload, folder):
    """Returns when it was made."""
    try:
        with zipfile.ZipFile(upload) as archive:
            infos = [info for info in archive.infolist() if not info.is_dir()]
            names = {info.filename for info in infos}
            if not NEEDED <= names or not all(NAME.fullmatch(name) for name in names):
                raise _refused()
            if sum(i.file_size for i in infos) > shutil.disk_usage(folder).free * 0.9:
                raise _refused(say("There isn't enough space for this backup on this server."))
            about = json.loads(archive.read(ABOUT))
            if about["format"] != FORMAT:
                raise _refused(say("This backup is from a newer version of Workshop."))
            for info in infos:
                path = folder / info.filename
                path.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as content, open(path, "xb", opener=_only_mine) as target:
                    shutil.copyfileobj(
                        content, target, 256 * 1024
                    )  # also checks that it is undamaged
            if not (folder / SECRET).read_text().strip():
                raise _refused()
            return datetime.fromisoformat(about["made_at"])
    except (
        zipfile.BadZipFile, ValueError, KeyError, TypeError, EOFError, NotImplementedError, RuntimeError,
        RecursionError, FileExistsError, NotADirectoryError, IsADirectoryError, zipfile.zlib.error,
    ) as problem:  # fmt: skip
        raise _refused() from problem


def _only_mine(path, flags):
    return os.open(path, flags, 0o600)


def _check_database(path):
    database = sqlite3.connect(path)
    try:
        if database.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise _refused()
        done = set(database.execute("SELECT app, name FROM django_migrations"))
        if not database.execute("SELECT 1 FROM people_user WHERE is_admin").fetchone():
            raise _refused()
    except sqlite3.DatabaseError as problem:
        raise _refused() from problem
    finally:
        database.close()
    if done - set(MigrationLoader(None).disk_migrations):
        raise _refused(say("This backup is from a newer version of Workshop."))


def _make_new(folder):
    """If it is from an older version, its tables get the form that they have now."""
    done = subprocess.run(
        [
            sys.executable,
            settings.BASE_DIR / "manage.py",
            "migrate",
            "--noinput",
            "--verbosity",
            "0",
        ],
        env=os.environ | {"DATA_DIR": str(folder)},
        cwd=settings.BASE_DIR,
        capture_output=True,
        text=True,
    )
    if done.returncode:
        print(done.stderr, file=sys.stderr)
        raise _refused()


def _put_in_place(folder):
    """All or nothing. Whoever signs up in the same moment comes before this or after it."""
    quote, moved = connection.ops.quote_name, []
    with connection.cursor() as cursor:
        cursor.execute("ATTACH DATABASE %s AS brought", [str(folder / DATABASE)])
        cursor.execute("PRAGMA foreign_keys=OFF")
        try:
            with transaction.atomic():
                if User.objects.exists():
                    raise _refused(say("Somebody has signed up here already."))
                if any(path.is_file() for path in settings.FILES_DIR.rglob("*")):
                    raise _refused(say("The folder “files” in the data folder isn't empty."))
                cursor.execute("SELECT name FROM brought.sqlite_master WHERE type = 'table'")
                tables = [name for (name,) in cursor.fetchall()]
                for table in tables:
                    cursor.execute(f"SELECT name FROM pragma_table_info({quote(table)}, 'brought')")
                    columns = ", ".join(quote(name) for (name,) in cursor.fetchall())
                    if table.startswith("sqlite_") and table != "sqlite_sequence":
                        continue
                    cursor.execute(f"DELETE FROM main.{quote(table)}")
                    cursor.execute(
                        f"INSERT INTO main.{quote(table)} ({columns}) SELECT {columns} FROM brought.{quote(table)}"
                    )
                _move_files(folder, moved)
        except BaseException:
            for path in moved:
                shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink()
            raise
        finally:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("DETACH DATABASE brought")


def _move_files(folder, moved):
    for name, target in (("files", settings.FILES_DIR), ("usage", settings.USAGE_ROOT)):
        target.mkdir(exist_ok=True)
        for path in (folder / name).glob("*"):
            new = target / path.name
            if new.is_dir():
                shutil.rmtree(new)  # there is no file in it, see above
            os.replace(path, new)
            moved.append(new)
    # Last, because there are such files already, and nothing can fail any more after that.
    os.replace(folder / PROTOCOL, settings.PROTOCOL)
    os.replace(folder / SECRET, settings.DATA_DIR / SECRET)
