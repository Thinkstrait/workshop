"""The only way to change folders and documents: it knows the rules. Call it inside a transaction,
with things that were read in the same one. Refused is the one of tasks.services."""

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from inbox.tell import tell_document
from tasks.services import Refused
from workshop.amounts import shortest
from workshop.says import later, say
from workshop.search import fold

from .access import Tree
from .models import (
    MEGABYTE,
    Content,
    Document,
    Download,
    Folder,
    Judgement,
    Limits,
    State,
    Version,
)


def megabytes(size):
    return f"{size / MEGABYTE:.2f}"


def used_in(project):
    """In bytes: all versions, also of what is in the bin, because they need the space, too."""
    versions = Version.objects.filter(document__project=project).order_by()
    return versions.aggregate(sum=Sum("size"))["sum"] or 0


# Files


def add_document(shelf, folder, values, new):
    _check_size(shelf.project, new, "file")
    document = Document.objects.create(
        project=shelf.project,
        folder=folder,
        title=values["title"],
        description=values["description"],
        kind=values["kind"],
    )
    _store(document, shelf.user, new, 1, "")
    return document


def add_version(document, user, new, note):
    check_reservation(document, user)
    same = document.versions.filter(fingerprint=new.fingerprint).first()
    if same:
        raise Refused(
            (
                "new_file",
                say(
                    "This is exactly the same file as version {number} of this document.",
                    number=same.number,
                ),
            )
        )
    _check_size(document.project, new, "new_file")
    _store(document, user, new, document.versions.first().number + 1, note)


def _store(document, user, new, number, note):
    new.version = Version(
        document=document,
        number=number,
        file=new.upload,
        name=new.name,
        size=new.size,
        fingerprint=new.fingerprint,
        picture_type=new.picture_type,
        note=note,
        uploaded_by=user,
    )
    new.version.save()
    if new.text is not None:
        Content.objects.create(version=new.version, text=new.text)


def _check_size(project, new, field):
    limits = Limits.now()
    if new.size > limits.file * MEGABYTE:
        raise Refused(
            (
                field,
                say(
                    "This file is too large. It has {size} megabytes, and the limit for a file is {file} megabytes.",
                    size=megabytes(new.size),
                    file=shortest(limits.file),
                ),
            )
        )
    used = used_in(project)
    if used + new.size > limits.project * MEGABYTE:
        raise Refused(
            (
                field,
                say(
                    "This file is too large for the space that is left. It has {size} megabytes, and the limit for all documents of a project is {project} megabytes, of which {used} are used.",
                    size=megabytes(new.size),
                    project=shortest(limits.project),
                    used=megabytes(used),
                ),
            )
        )


def same_elsewhere(shelf, document):
    """Other documents of the project with the same file, as far as this person sees them:
    [(document, number of the version)]"""
    fingerprint = document.shown.fingerprint
    others = shelf.versions().filter(fingerprint=fingerprint, document__project=shelf.project)
    numbers = {}
    for version in others.exclude(document=document):  # the newest first
        numbers.setdefault(version.document_id, version.number)
    rows = shelf.rows(shelf.documents().filter(pk__in=list(numbers)))
    return [(row, numbers[row.pk]) for row in rows]


def note_downloads(user, versions, in_zip=False):
    Download.objects.bulk_create(
        [Download(version=version, user=user, in_zip=in_zip) for version in versions],
        batch_size=500,
    )


# Documents


def check_reservation(document, user):
    if document.reserved_by_id and document.reserved_by_id != user.pk:
        raise Refused(
            (
                None,
                say(
                    "“{title}” is reserved by {name}. Nobody else can change it until it is given back, or a manager takes the reservation away.",
                    title=document.title,
                    name=document.reserved_by.name,
                ),
            )
        )


def save_document(document, user, values):
    check_reservation(document, user)
    for name in ("title", "description", "kind", "folder"):
        setattr(document, name, values[name])
    # Only on the page when it is set, see models.InBin.
    document.managers_only = document.managers_only and values.get("still_limited", True)
    document.edits += 1
    document.save(
        update_fields=["title", "description", "kind", "folder", "managers_only", "edits"]
    )


def reserve(document, user):
    check_reservation(document, user)
    if not document.reserved_by_id:
        document.reserved_by, document.reserved_at = user, timezone.now()
        document.save(update_fields=["reserved_by", "reserved_at"])


def give_back(document, user, rights):
    if not document.reserved_by_id:
        return
    if document.reserved_by_id != user.pk and not rights.manage:
        raise PermissionDenied(
            say("Only a manager can take away the reservation of somebody else.")
        )
    document.reserved_by = document.reserved_at = None
    document.save(update_fields=["reserved_by", "reserved_at"])


def link(document, user, task):
    check_reservation(document, user)
    document.tasks.add(task)


def unlink(document, user, task):
    check_reservation(document, user)
    document.tasks.remove(task)


# Checking


def judge(document, user, state, reason=""):
    """Hands the newest version in (being checked), releases it or sends it back (draft)."""
    check_reservation(document, user)
    version = document.shown
    if state == State.CHECKING:
        if version.state != State.DRAFT:
            raise Refused(
                (
                    None,
                    say(
                        "Only a draft can be handed in. This is {version}.", version=_said(version)
                    ),
                )
            )
    else:
        if version.state != State.CHECKING:
            raise Refused(
                (
                    None,
                    say(
                        "This isn't handed in for checking, so nobody can judge it. It is {version}.",
                        version=_said(version),
                    ),
                )
            )
        if version.uploaded_by_id == user.pk:
            raise Refused(
                (
                    None,
                    say(
                        "You have uploaded version {number} yourself. Another manager has to release it or send it back.",
                        number=version.number,
                    ),
                )
            )
    version.state = state
    version.save(update_fields=["state"])
    Judgement.objects.create(version=version, user=user, state=state, reason=reason)
    if state == State.CHECKING:
        tell_document(user, document, version)


def _said(version):
    return {
        State.DRAFT: say("a draft"),
        State.CHECKING: say("being checked"),
        State.RELEASED: "released",
    }[version.state]


# Folders

INTO_ITSELF = later("A folder can't be moved into itself or a folder inside it.")


def _taken(tree, parent, name, folder=None):
    """Whether another folder there has this name. No matter if in capitals, because on most
    computers this makes no difference when a ZIP file is unpacked."""
    return any(
        fold(other.name) == fold(name)
        for other in tree.children.get(parent and parent.pk, [])
        if other.deleted_at is None and other != folder
    )


def add_folder(shelf, parent, name, managers_only):
    # It could be a folder that this person can't see, so nothing more is said about it.
    if _taken(shelf.tree, parent, name):
        raise Refused(
            ("folder_name", say("There is already a folder “{name}” in this place.", name=name))
        )
    return Folder.objects.create(
        project=shelf.project, parent=parent, name=name, managers_only=managers_only
    )


def save_folder(shelf, folder, name, parent, managers_only, for_clients):
    if parent and folder in parent.path:
        raise Refused(("move_to", INTO_ITSELF))
    if _taken(shelf.tree, parent, name, folder):
        raise Refused(
            ("rename", say("There is already a folder “{name}” in that place.", name=name))
        )
    folder.name, folder.parent, folder.managers_only = name, parent, managers_only
    folder.for_clients = for_clients
    folder.edits += 1
    folder.save(update_fields=["name", "parent", "managers_only", "for_clients", "edits"])


# The bin


def _documents_in(folders):
    """Without those that were thrown away on their own."""
    return Document.objects.filter(folder__in=[one.pk for one in folders], deleted_at=None)


def _to_bin(thing, user):
    thing.deleted_at, thing.deleted_by = timezone.now(), user
    thing.save(update_fields=["deleted_at", "deleted_by"])


def delete_document(document, user):
    check_reservation(document, user)
    _to_bin(document, user)


def delete_folder(shelf, folder):
    within = shelf.tree.inside(folder)
    if not shelf.rights.manage and (
        any(one.limited for one in within)
        or _documents_in(within).filter(managers_only=True).exists()
    ):
        raise Refused((None, say("This folder can only be deleted by a manager.")))
    reserved = _documents_in(within).exclude(reserved_by=None).exclude(reserved_by=shelf.user)
    for document in reserved.select_related("reserved_by")[:1]:
        check_reservation(document, shelf.user)
    _to_bin(folder, shelf.user)


def bring_back(tree, thing):
    """To where it was, or to the top if that folder isn't there any more. What only managers could
    see there stays like that. Says how it is now, in sentences."""
    is_folder = isinstance(thing, Folder)
    field = "parent" if is_folder else "folder"
    above = tree.folders.get(getattr(thing, f"{field}_id"))
    if above and above.gone:
        thing.managers_only = thing.managers_only or above.limited
        setattr(thing, field, None)
        above = None
    before, count = str(thing), 1
    while is_folder and _taken(tree, above, thing.name, thing):
        count += 1
        thing.name = f"{before} ({count})"
    thing.deleted_at = thing.deleted_by = None
    thing.edits += 1
    thing.save()
    notes = [
        say(
            "“{before}” is back {above}.",
            before=before,
            above=say("in {way}", way=above.way) if above else say("at the top"),
        )
    ]
    if count > 1:
        notes.append(
            say(
                "It is called “{name}” now, because there is another “{before}”.",
                name=thing.name,
                before=before,
            )
        )
    if thing.managers_only:
        notes.append(say("Only managers see it. Open it to change that."))
    return notes


def delete_for_good(tree, thing):
    """With all versions. What was thrown away on its own before stays in the bin."""
    if isinstance(thing, Folder):
        within = tree.inside(thing)
        documents = _documents_in(within)
        for limited in (True, False):
            pks = [one.pk for one in within if one.limited == limited]
            keep = {"managers_only": True} if limited else {}
            others = Document.objects.filter(folder__in=pks).exclude(deleted_at=None)
            others.update(folder=None, **keep)
            others = Folder.objects.filter(parent__in=pks).exclude(deleted_at=None)
            others.update(parent=None, **keep)
    else:
        documents = Document.objects.filter(pk=thing.pk)
    files = [version.file for version in Version.objects.filter(document__in=documents)]
    documents.delete()
    if isinstance(thing, Folder):
        # From the bottom up: then nothing is left that deleting one would have to look for.
        for folder in reversed(within):
            folder.delete()
    transaction.on_commit(lambda: [file.delete(save=False) for file in files])


def in_bin(project):
    """What managers can bring back, the last one first."""
    tree = Tree(project)
    things = [folder for folder in tree.folders.values() if folder.deleted_at]
    for folder in things:
        folder.above = folder.path[-2] if len(folder.path) > 1 else None
        within = tree.inside(folder)
        folder.count = _documents_in(within).count()
        folder.size = _size(Q(document__in=_documents_in(within)))
    documents = Document.objects.filter(project=project).exclude(deleted_at=None)
    for document in documents.select_related("deleted_by"):
        document.above = tree.folders.get(document.folder_id)
        document.size = _size(Q(document=document))
        things.append(document)
    for thing in things:
        thing.is_folder = isinstance(thing, Folder)
        thing.size = megabytes(thing.size)
    return sorted(things, key=lambda thing: thing.deleted_at, reverse=True)


def _size(which):
    return Version.objects.filter(which).order_by().aggregate(sum=Sum("size"))["sum"] or 0
