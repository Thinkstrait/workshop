"""A folder with everything in it as one ZIP file. It is sent while it is made, so that also a large
one begins at once and needs no space on the disk."""

import re
import zipfile
from pathlib import PurePath

from django.utils import timezone

from workshop.search import fold

# Making them smaller would only take time.
PACKED = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".zip", ".docx", ".xlsx", ".mp4"}


def file_name(name):
    """Without what isn't possible in the name of a file on Windows, or would lead elsewhere."""
    name = re.sub(r'[\x00-\x1f\x7f<>:"/\\|?*]', "-", name).rstrip(". ").lstrip(" ")
    return name or "unnamed"


def _free(name, taken, is_file):
    """The name, or like "plan (2).pdf" if there is one already in the same folder."""
    stem, suffix = name, ""
    if is_file:
        suffix = PurePath(name).suffix
        stem = name.removesuffix(suffix) if suffix else name
    found, count = name, 1
    while fold(found) in taken:
        count += 1
        found = f"{stem} ({count}){suffix}"
    taken.add(fold(found))
    return found


def places(shelf, folder, documents):
    """[(name in the ZIP file, version)], without a version for a folder"""
    in_folder = {}
    for document in documents:
        in_folder.setdefault(document.folder_id, []).append(document)
    found, waiting = [], [(folder, "")]
    while waiting:
        folder, way = waiting.pop(0)
        taken = set()
        for child in shelf.folders_in(folder):
            inside = f"{way}{_free(file_name(child.name), taken, False)}/"
            found.append((inside, None))
            waiting.append((child, inside))
        for document in in_folder.get(folder and folder.pk, []):
            name = _free(file_name(document.shown.name), taken, True)
            found.append((way + name, document.shown))
    return found


class _Outlet:
    """What zipfile writes, to be taken away piece by piece."""

    def __init__(self):
        self.parts = []

    def write(self, data):
        self.parts.append(bytes(data))
        return len(data)

    def flush(self):
        pass

    def take(self):
        parts, self.parts = self.parts, []
        return b"".join(parts)


def pieces(entries):
    outlet = _Outlet()
    with zipfile.ZipFile(outlet, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, version in entries:
            when = timezone.localtime(version.uploaded_at if version else None)
            info = zipfile.ZipInfo(name, when.timetuple()[:6])
            if version is None:
                info.external_attr = 0o40755 << 16 | 0x10
                archive.writestr(info, b"")
                continue
            packed = PurePath(name).suffix.lower() in PACKED
            info.compress_type = zipfile.ZIP_STORED if packed else zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            info.file_size = version.size  # so that it knows whether it is a very large one
            with version.file.open("rb") as content, archive.open(info, "w") as target:
                while chunk := content.read(256 * 1024):
                    target.write(chunk)
                    if data := outlet.take():
                        yield data
        # Leaving the block writes the list of contents.
    yield outlet.take()
