from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import FileResponse, Http404, StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_POST, require_safe

from people.views import require_admin
from tasks.changing import open_task
from tasks.fields import number_in
from tasks.services import Refused
from workshop.amounts import shortest
from workshop.says import later, say

from . import services, zips
from .access import Tree, open_document, open_shelf
from .finding import found_on
from .forms import (
    DocumentForm,
    EditDocumentForm,
    FindForm,
    FolderForm,
    LimitsForm,
    LinkForm,
    NewDocumentForm,
    NewFolderForm,
    SendBackForm,
    VersionForm,
)
from .models import Download, Folder, Limits, State
from .reading import NewFile

CHANGED = later(
    "Not saved: somebody else has changed this since you opened it. The page shows the present state now."
)
NEWER_VERSION = later(
    "Nothing was done: there is a newer version, or a different state, than on the page that you had before you. This is the present one."
)


class Stale(Exception):
    """The person has decided about something that is different by now."""


def _explain(form, refusal):
    for name, reason in refusal.reasons:
        form.add_error(name if name in form.fields else None, reason)


def _limit():
    return shortest(Limits.now().file)


# Folders


def _folder_address(project, folder):
    if folder is None:
        return redirect("documents", project.key)
    return redirect("folder", project.key, folder.pk)


def folder(request, key, pk=None):
    """The top of a project, or a folder. Sent to its address are the changes of the folder."""
    if request.method != "POST" or pk is None:
        return _folder_page(request, key, pk)
    form = None
    try:
        with transaction.atomic():
            shelf = open_shelf(request.user, key)
            shelf.rights.require_work()
            here = shelf.folder(pk)
            form = FolderForm(request.POST, shelf=shelf, folder=here)
            valid = form.is_valid()
            values = form.cleaned_data
            if values.get("version") != here.edits:
                raise Stale
            if valid:
                services.save_folder(
                    shelf,
                    here,
                    values["rename"],
                    values["move_to"],
                    values["limited"],
                    values["for_clients"],
                )
    except Stale:
        return _folder_page(request, key, pk, reasons=[CHANGED], status=409)
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        return _folder_page(request, key, pk, folder_form=form, reasons=form.reasons())
    messages.success(request, say("Saved."))
    return redirect("folder", key, pk)


def _folder_page(request, key, pk, reasons=(), status=None, **forms):
    shelf = open_shelf(request.user, key)
    here = shelf.folder(pk)
    rights, limits = shelf.rights, Limits.now()
    if rights.work:
        forms.setdefault("new_folder_form", NewFolderForm(manage=rights.manage))
        forms.setdefault("document_form", NewDocumentForm(limit=shortest(limits.file)))
        if here:
            forms.setdefault("folder_form", FolderForm(shelf=shelf, folder=here))
    return render(
        request,
        "documents/folder.html",
        {
            "project": shelf.project,
            "rights": rights,
            "folder": here,
            "folders": shelf.folders_in(here),
            "documents": shelf.rows(shelf.documents().filter(folder=here)),
            "used": services.megabytes(services.used_in(shelf.project)),
            "project_limit": shortest(limits.project),
            "reasons": reasons,
            **forms,
        },
        status=status or (422 if reasons else 200),
    )


def add_folder(request, key, pk=None):
    if request.method != "POST":
        return _folder_page(request, key, pk)
    try:
        with transaction.atomic():
            shelf = open_shelf(request.user, key)
            shelf.rights.require_work()
            here = shelf.folder(pk)
            if request.POST.get("managers_only"):
                shelf.rights.require_manage()
            form = NewFolderForm(request.POST, manage=shelf.rights.manage)
            if form.is_valid():
                values = form.cleaned_data
                limited = values.get("managers_only", False)
                services.add_folder(shelf, here, values["folder_name"], limited)
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        return _folder_page(request, key, pk, new_folder_form=form, reasons=form.reasons())
    return _folder_address(shelf.project, here)


def upload(request, key, pk=None):
    if request.method != "POST":
        return _folder_page(request, key, pk)
    shelf = open_shelf(request.user, key)
    shelf.rights.require_work()
    shelf.folder(pk)
    form = NewDocumentForm(request.POST, request.FILES, limit=_limit())
    if not form.is_valid():
        return _folder_page(request, key, pk, document_form=form, reasons=form.reasons())
    new = NewFile(form.cleaned_data["file"])
    try:
        with transaction.atomic():
            shelf = open_shelf(request.user, key)  # it can be different by now
            shelf.rights.require_work()
            here = shelf.folder(pk)
            made = services.add_document(shelf, here, form.cleaned_data, new)
            document = shelf.rows(shelf.documents().filter(pk=made.pk))[0]
            same = services.same_elsewhere(shelf, document)
    except Refused as refusal:
        _explain(form, refusal)
        return _folder_page(request, key, pk, document_form=form, reasons=form.reasons())
    except BaseException:
        new.throw_away()
        raise
    if same:
        messages.info(
            request,
            say("“{document}” is uploaded. {same}", document=document, same=_same_text(same)),
        )
    return _folder_address(shelf.project, here)


def _same_text(same):
    places = ", ".join(
        say(
            "“{other}” (version {number}{way})",
            other=other,
            number=number,
            way=", in " + other.way if other.way else "",
        )
        for other, number in same
    )
    return say("The same file is already in this project: {places}.", places=places)


@require_POST
def delete_folder(request, key, pk):
    try:
        with transaction.atomic():
            shelf = open_shelf(request.user, key)
            shelf.rights.require_work()
            here = shelf.folder(pk)
            services.delete_folder(shelf, here)
    except Refused as refusal:
        return _folder_page(request, key, pk, reasons=[reason for _, reason in refusal.reasons])
    messages.success(request, say("The folder “{here}” is in the bin.", here=here))
    return _folder_address(shelf.project, here.path[-2] if len(here.path) > 1 else None)


@require_GET
def as_zip(request, key, pk=None):
    with transaction.atomic():
        shelf = open_shelf(request.user, key)
        here = shelf.folder(pk)
        entries = zips.places(shelf, here, shelf.rows(shelf.documents()))
        versions = [version for _, version in entries if version]
        services.note_downloads(request.user, versions, in_zip=True)
    name = zips.file_name(here.name if here else f"{shelf.project.key} documents")
    return StreamingHttpResponse(
        zips.pieces(entries),
        content_type="application/zip",
        headers={"Content-Disposition": content_disposition_header(True, f"{name}.zip")},
    )


# Documents


def document(request, number):
    if request.method != "POST":
        return _document_page(request, number)
    try:
        with transaction.atomic():
            document, shelf = open_document(request.user, number)
            shelf.rights.require_work()
            form = EditDocumentForm(request.POST, shelf=shelf, document=document)
            valid = form.is_valid()
            values = form.cleaned_data
            if values.get("version") != document.edits:
                raise Stale
            if valid:
                values["folder"] = values["move_to"]
                services.save_document(document, request.user, values)
    except Stale:
        return _document_page(request, number, reasons=[CHANGED], status=409, typed=form)
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        return _document_page(request, number, form=form, reasons=form.reasons())
    messages.success(request, say("Saved."))
    return redirect("document", number)


def _document_page(request, number, reasons=(), status=None, typed=None, **forms):
    """typed: a form that wasn't saved because it was out of date"""
    document, shelf = open_document(request.user, number)
    rights = shelf.rights
    if rights.work:
        forms.setdefault("form", EditDocumentForm(shelf=shelf, document=document))
        forms.setdefault("version_form", VersionForm(limit=_limit()))
        forms.setdefault("send_back_form", SendBackForm())
        forms.setdefault("link_form", LinkForm())
    versions = shelf.versions().filter(document=document).select_related("uploaded_by")
    versions = versions.prefetch_related("judgements__user")
    judgements = list(document.shown.judgements.select_related("user"))
    sent_back = judgements[-1] if judgements and judgements[-1].state == State.DRAFT else None
    tasks = document.tasks.visible_to(request.user).select_related("project", "status")
    downloads = Download.objects.filter(version__document=document)
    return render(
        request,
        "documents/document.html",
        {
            "document": document,
            "project": document.project,
            "rights": rights,
            "path": shelf.folders[document.folder_id].path if document.folder_id else [],
            "versions": versions,
            "sent_back": sent_back,
            "same": services.same_elsewhere(shelf, document) if rights.work else [],
            "tasks": tasks,
            "downloads": downloads.select_related("user", "version") if rights.reads_all else None,
            "mine": document.reserved_by_id == request.user.pk,
            "own_version": document.shown.uploaded_by_id == request.user.pk,
            "typed": [
                (form_field.label, form_field.data)
                for form_field in (typed or [])
                if form_field.name in DocumentForm.base_fields
            ],
            "reasons": reasons,
            **forms,
        },
        status=status or (422 if reasons else 200),
    )


def add_version(request, number):
    if request.method != "POST":
        return redirect("document", number)
    _, shelf = open_document(request.user, number)
    shelf.rights.require_work()
    form = VersionForm(request.POST, request.FILES, limit=_limit())
    if not form.is_valid():
        return _document_page(request, number, version_form=form, reasons=form.reasons())
    new = NewFile(form.cleaned_data["new_file"])
    try:
        with transaction.atomic():
            document, shelf = open_document(request.user, number)  # it can be different by now
            shelf.rights.require_work()
            services.add_version(document, request.user, new, form.cleaned_data["note"])
    except Refused as refusal:
        _explain(form, refusal)
        return _document_page(request, number, version_form=form, reasons=form.reasons())
    except BaseException:
        new.throw_away()
        raise
    return redirect("document", number)


def _act(request, number, do, form=None, form_name=""):
    """What a button on the page of a document does. do gets the document and the shelf."""
    if request.method != "POST":
        return redirect("document", number)
    try:
        with transaction.atomic():
            document, shelf = open_document(request.user, number)
            if form is None or form.is_valid():
                do(document, shelf)
            else:
                shelf.rights.require_work()
    except Stale:
        return _document_page(request, number, reasons=[NEWER_VERSION], status=409)
    except Refused as refusal:
        reasons = [reason for _, reason in refusal.reasons]
        forms = {form_name: form} if form else {}
        return _document_page(request, number, reasons=reasons, **forms)
    if form and form.errors:
        return _document_page(request, number, reasons=form.reasons(), **{form_name: form})
    return redirect("document", number)


def reserve(request, number):
    def do(document, shelf):
        shelf.rights.require_work()
        services.reserve(document, request.user)

    return _act(request, number, do)


def give_back(request, number):
    def do(document, shelf):
        services.give_back(document, request.user, shelf.rights)

    return _act(request, number, do)


def judge(request, number, state):
    form = SendBackForm(request.POST) if state == State.DRAFT else None

    def do(document, shelf):
        if state == State.CHECKING:
            shelf.rights.require_work()
        else:
            shelf.rights.require_manage()
        # Nobody judges what they haven't seen.
        if request.POST.get("seen") != f"{document.shown.number} {document.shown.state}":
            raise Stale
        reason = form.cleaned_data["reason"] if form else ""
        services.judge(document, request.user, state, reason)

    return _act(request, number, do, form, "send_back_form")


def link_task(request, number):
    form = LinkForm(request.POST)

    def do(document, shelf):
        shelf.rights.require_work()
        typed = form.cleaned_data["task_number"]
        try:
            task, rights = open_task(request.user, number_in(typed) or 0)
        except Http404:
            form.add_error("task_number", say("There is no task {typed}.", typed=typed))
            return
        rights.require_work()
        services.link(document, request.user, task)

    return _act(request, number, do, form, "link_form")


def unlink_task(request, number, task):
    def do(document, shelf):
        shelf.rights.require_work()
        found, _ = open_task(request.user, task)
        services.unlink(document, request.user, found)

    return _act(request, number, do)


def delete_document(request, number):
    gone = None

    def do(document, shelf):
        nonlocal gone
        shelf.rights.require_work()
        services.delete_document(document, request.user)
        gone = document

    answer = _act(request, number, do)
    if gone is None:
        return answer
    messages.success(request, say("“{gone}” is in the bin.", gone=gone))
    return _folder_address(gone.project, gone.folder)


def _open_version(user, number, version):
    document, shelf = open_document(user, number)
    return get_object_or_404(shelf.versions().filter(document=document), number=version)


@require_safe
def download(request, number, version):
    with transaction.atomic():
        version = _open_version(request.user, number, version)
        content = _content(version)
        if request.method == "GET":
            services.note_downloads(request.user, [version])
    # Always saved, never shown: a file could contain a page with scripts.
    return FileResponse(
        content,
        as_attachment=True,
        filename=version.name,
        content_type="application/octet-stream",
    )


@require_safe
def picture(request, number, version):
    """For the page of the document. That isn't a download."""
    version = _open_version(request.user, number, version)
    if not version.picture_type:
        raise Http404
    answer = FileResponse(_content(version), content_type=version.picture_type)
    # An SVG file can contain scripts; they don't run even when somebody opens this address.
    answer["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return answer


def _content(version):
    try:
        return version.file.open("rb")
    except FileNotFoundError:
        raise Http404 from None


# Finding, the bin, the limits


@require_safe
def find(request, key):
    shelf = open_shelf(request.user, key)
    form = FindForm(request.GET or None)
    text = form.cleaned_data["search"] if form.is_valid() else ""
    return render(
        request,
        "documents/find.html",
        {
            "project": shelf.project,
            "rights": shelf.rights,
            "form": form,
            "text": text,
            "documents": found_on(shelf, text) if text else [],
        },
    )


def _open_bin(request, key):
    shelf = open_shelf(request.user, key)
    if not shelf.rights.reads_all:
        raise PermissionDenied(say("Only a manager of this project can see the bin."))
    if request.method == "POST":
        shelf.rights.require_open()
    return shelf


@require_safe
def bin_page(request, key):
    shelf = _open_bin(request, key)
    things = services.in_bin(shelf.project)
    return render(
        request,
        "documents/bin.html",
        {"project": shelf.project, "rights": shelf.rights, "things": things},
    )


@require_POST
def from_bin(request, key, pk, model, back):
    with transaction.atomic():
        shelf = _open_bin(request, key)
        things = model.objects.filter(project=shelf.project).exclude(deleted_at=None)
        thing = get_object_or_404(things, pk=pk)
        tree = Tree(shelf.project)
        thing = tree.folders[pk] if model is Folder else thing
        if back:
            messages.success(request, " ".join(services.bring_back(tree, thing)))
        else:
            services.delete_for_good(tree, thing)
            messages.success(request, say("“{thing}” is deleted for good.", thing=thing))
    return redirect("bin", key)


def limits(request):
    require_admin(request.user)
    now = Limits.now()
    form = LimitsForm(
        request.POST if request.method == "POST" else None,
        initial={"file_limit": now.file, "project_limit": now.project},
    )
    if form.is_valid():
        values = form.cleaned_data
        Limits.objects.update_or_create(
            pk=1, defaults={"file": values["file_limit"], "project": values["project_limit"]}
        )
        messages.success(request, say("The limits are saved."))
        return redirect("limits")
    return render(
        request,
        "documents/limits.html",
        {"form": form, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )
