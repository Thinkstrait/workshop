"""What is in a file that somebody uploads."""

import codecs
import hashlib
from pathlib import PurePath

from workshop.search import fold

TEXT_FILES = {".txt", ".md", ".csv"}
MOST_TEXT = 50 * 1024 * 1024  # what is behind that isn't searched


class NewFile:
    """Everything that takes long is done here, before the database is locked."""

    def __init__(self, upload):
        self.upload, self.name, self.size = upload, upload.name, upload.size
        self.fingerprint = _fingerprint(upload)
        self.picture_type = picture_type_of(upload)
        self.text = None
        if PurePath(self.name).suffix.lower() in TEXT_FILES:
            upload.seek(0)
            self.text = fold(decode(upload.read(MOST_TEXT)))
        upload.seek(0)
        self.version = None  # the one that it became, see services

    def throw_away(self):
        """Nothing came of it: what was undone in the database must not stay on the disk."""
        if self.version:
            self.version.file.delete(save=False)


def _fingerprint(upload):
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    return digest.hexdigest()


def picture_type_of(upload):
    """Goes by the content, because the name can be wrong. Only what browsers can show."""
    upload.seek(0)
    head = upload.read(4096)
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp"
    if head[4:12] in (b"ftypavif", b"ftypavis"):
        return "image/avif"
    if head[:2] == b"BM" and head[6:10] == b"\0\0\0\0":
        return "image/bmp"
    if upload.name.lower().endswith(".svg") and b"<svg" in head:
        return "image/svg+xml"
    return ""


def decode(content):
    if content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return content.decode("utf-16", "replace")
    complete = len(content) < MOST_TEXT  # otherwise there can be half a character at the end
    try:
        return codecs.getincrementaldecoder("utf-8-sig")().decode(content, final=complete)
    except UnicodeDecodeError:
        return content.decode("cp1252", "replace")  # what older programs on Windows write
