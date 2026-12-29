"""A copy of everything as one ZIP file, made while people are working.

For a moment nobody else can write into the database. In this moment we begin to read it, which freezes
what we see, and we give all files a second name in a folder of our own, so that they stay even if
somebody deletes them. So the database, the files and the protocol belong together. Everything that
takes long is done after that moment, while the others go on.

In the ZIP file:
  backup.json        which version of this format it is, and when it was made
  workshop.sqlite3   the database, without the browsers in which people are signed in
  files/             the files that people have uploaded
  protocol.jsonl     see protocol.book
  secret_key         codes and keys in the database only work together with it
  usage/             when each key was used last, see api.usage"""

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from documents.zips import _Outlet

FORMAT = 1
ABOUT, DATABASE, PROTOCOL, SECRET = (
    "backup.json",
    "workshop.sqlite3",
    "protocol.jsonl",
    "secret_key",
)
FOLDERS = ("files", "usage")
SIGNED_IN = ("django_session", "people_signin")


def take():
    """Returns the folder with the copy. Whoever calls it has to delete it."""
    folder = Path(tempfile.mkdtemp(prefix="backup-", dir=settings.UPLOAD_DIR))
    source = sqlite3.connect(settings.DATABASES["default"]["NAME"], timeout=20)
    try:
        with transaction.atomic():  # nobody else writes now
            source.execute("BEGIN")
            source.execute(
                "SELECT COUNT(*) FROM sqlite_master"
            ).fetchone()  # from here on it is frozen
            _second_names(settings.FILES_DIR, folder / "files")
            for name, path in ((PROTOCOL, settings.PROTOCOL), (SECRET, settings.DATA_DIR / SECRET)):
                if path.exists():
                    shutil.copyfile(path, folder / name)
            if settings.USAGE_ROOT.exists():
                shutil.copytree(settings.USAGE_ROOT, folder / "usage")
        _copy_database(source, folder / DATABASE)
        about = {"format": FORMAT, "made_at": timezone.localtime().isoformat(timespec="seconds")}
        (folder / ABOUT).write_text(json.dumps(about))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    finally:
        source.close()
    return folder


def _second_names(there, here):
    """A file is written once and never changed, so a second name is as good as a copy."""
    here.mkdir()
    for way, _, names in os.walk(there):
        inside = here / Path(way).relative_to(there)
        inside.mkdir(exist_ok=True)
        for name in names:
            old = Path(way, name)
            try:
                os.link(old, inside / name)
            except FileNotFoundError:
                pass  # just deleted: then nothing in the database belongs to it any more
            except OSError:  # not possible on every kind of disk
                shutil.copyfile(old, inside / name)


def _copy_database(source, path):
    copy = sqlite3.connect(path)
    try:
        source.backup(copy)
        source.rollback()
        copy.execute("PRAGMA secure_delete=ON")
        for table in SIGNED_IN:
            copy.execute(f"DELETE FROM {connection.ops.quote_name(table)}")
        copy.commit()
        copy.execute("PRAGMA journal_mode=DELETE")  # all of it is in this one file then
    finally:
        copy.close()


def pieces(folder):
    """The ZIP file, sent while it is made. The folder is deleted at the end, also if nobody waits
    for it any more."""
    outlet = _Outlet()
    try:
        with zipfile.ZipFile(outlet, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(path for path in folder.rglob("*") if path.is_file()):
                yield from _piece(archive, outlet, path, path.relative_to(folder).as_posix())
        yield outlet.take()
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _piece(archive, outlet, path, name):
    there = path.stat()
    when = max(datetime.fromtimestamp(there.st_mtime), datetime(1980, 1, 1))
    info = zipfile.ZipInfo(name, when.timetuple()[:6])
    # Most of what people upload is packed already.
    info.compress_type = zipfile.ZIP_STORED if name.startswith("files/") else zipfile.ZIP_DEFLATED
    info.external_attr = 0o100600 << 16
    info.file_size = there.st_size  # so that it knows whether it is a very large one
    with path.open("rb") as content, archive.open(info, "w") as target:
        while chunk := content.read(256 * 1024):
            target.write(chunk)
            if part := outlet.take():
                yield part
