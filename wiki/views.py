from django.contrib import messages
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST, require_safe

from documents.reading import NewFile
from tasks.forms import FileForm
from tasks.services import Refused
from workshop.says import say

from . import services
from .access import open_wiki
from .forms import CompareForm, PageForm
from .links import linked_from, missing, unlinked
from .merging import compare as compare_lines
from .models import PageFile
from .services import Conflict
from .shown import Showing
from .text import clean_title
from .tree import as_lists, in_order


def _render(request, wiki, template, more, status=200):
    # "project" and "rights" are what the heading of a project needs.
    about = {"wiki": wiki, "project": wiki.project, "rights": wiki.rights}
    return render(request, f"wiki/{template}.html", about | more, status=status)


@require_safe
def tree(request, key=None):
    wiki = open_wiki(request.user, key)
    rows = in_order(wiki.pages().defer("text"))
    return _render(request, wiki, "tree", {"tree": as_lists(rows)})


@require_safe
def lists(request, key=None):
    wiki = open_wiki(request.user, key)
    return _render(request, wiki, "lists", {"unlinked": unlinked(wiki), "missing": missing(wiki)})


# One page


@require_safe
def page(request, title, key=None):
    wiki = open_wiki(request.user, key)
    found = wiki.named(title)
    if found is None:
        return _render(request, wiki, "no_page", {"title": clean_title(title)}, status=404)
    if found.title != title:
        return redirect(wiki.page_address(found))
    return _page(request, wiki, found.pk)


def _page(request, wiki, pk, reasons=(), status=None):
    page = wiki.page(pk)
    showing = Showing(wiki)
    html = showing.page(page)
    way_up = []
    while (above := way_up[0] if way_up else page).parent_id:
        way_up.insert(0, above.parent)
    return _render(
        request,
        wiki,
        "page",
        {
            "page": page,
            "html": html,
            "contents": showing.contents,
            "put_in": showing.put_in.values(),
            "way_up": way_up,
            "under": sorted(page.children.defer("text"), key=lambda child: child.key),
            "here": linked_from(wiki, page),
            "files": page.files.select_related("added_by"),
            "file_form": FileForm(),
            "newest": page.versions.select_related("user").first(),
            "may_change": wiki.may_change(page),
            "reasons": reasons,
        },
        status=status or (422 if reasons else 200),
    )


def _form_page(request, wiki, form, page=None, reasons=(), status=None, **more):
    """For a new page, or for one that is there."""
    return _render(
        request,
        wiki,
        "edit",
        {"form": form, "page": page, "reasons": reasons, **more},
        status=status or (422 if reasons else 200),
    )


def _explain(form, refusal):
    for field, reason in refusal.reasons:
        form.add_error(field, reason)


def new_page(request, key=None):
    wiki = open_wiki(request.user, key)
    wiki.require_write()
    if request.method != "POST":
        wanted = {name: request.GET.get(name, "") for name in ("title", "under")}
        return _form_page(request, wiki, PageForm(wiki=wiki, initial=wanted))
    try:
        with transaction.atomic():
            wiki = open_wiki(request.user, key)
            wiki.require_write()
            form = PageForm(request.POST, wiki=wiki)
            if form.is_valid():
                saved = services.make_page(wiki, form.cleaned_data)
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        return _form_page(request, wiki, form, reasons=form.reasons())
    return redirect(wiki.page_address(saved.page))


def edit(request, pk, key=None):
    """Whatever happens, what somebody has written is on the next page or it is saved."""
    wiki = open_wiki(request.user, key)
    if request.method != "POST":
        page = wiki.page(pk)
        wiki.require_change(page)
        initial = {
            "title": page.title,
            "text": page.text,
            "under": page.parent and page.parent.title,
            "version": page.version,
        }
        return _form_page(request, wiki, PageForm(wiki=wiki, page=page, initial=initial), page)
    try:
        with transaction.atomic():
            wiki = open_wiki(request.user, key)
            wiki.require_write()
            page = wiki.pages().select_related("parent").filter(pk=pk).first()
            if page is None:
                return _deleted_meanwhile(request, wiki)
            form = PageForm(request.POST, wiki=wiki, page=page)
            if not wiki.may_change(page):
                reasons = [
                    say("Not saved: {page} Your text is still here.", page=wiki.why_protected(page))
                ]
                return _form_page(request, wiki, form, page, reasons, status=403)
            if form.is_valid():
                saved = services.save_page(
                    wiki, page, form.cleaned_data["version"], form.cleaned_data
                )
    except Conflict:
        return _changed_meanwhile(request, wiki, pk)
    except Refused as refusal:
        _explain(form, refusal)
    if form.errors:
        return _form_page(request, wiki, form, wiki.page(pk), reasons=form.reasons())
    if form.cleaned_data["version"] != saved.page.version - 1:
        who = ", ".join(saved.others) or say("You")
        messages.info(
            request,
            say("{who} had changed other parts of this page meanwhile. Now it has both.", who=who),
        )
    if saved.corrected:
        places = "place" if saved.corrected == 1 else "places"
        messages.info(
            request,
            say(
                "The links to this page were corrected in {corrected} other {places}.",
                corrected=saved.corrected,
                places=places,
            ),
        )
    return redirect(wiki.page_address(saved.page))


def _deleted_meanwhile(request, wiki):
    form = PageForm(request.POST, wiki=wiki)
    reasons = [
        say(
            "Not saved: somebody has deleted this page meanwhile. Your text is still here. If you save it now, the page is made again."
        )
    ]
    return _form_page(request, wiki, form, reasons=reasons, status=409)


def _changed_meanwhile(request, wiki, pk):
    """The form keeps what the person has written, and from now on knows the present version. So
    saving it again takes theirs."""
    page = wiki.page(pk)
    entries = request.POST.copy()
    seen = entries.get("version", "")
    entries["version"] = page.version
    base = page.versions.filter(number=seen).first() if seen.isdecimal() else None
    since = page.versions.filter(number__gt=base.number if base else 0).select_related("user")
    form = PageForm(entries, wiki=wiki, page=page)
    return _form_page(
        request,
        wiki,
        form,
        page,
        [
            say(
                "Not saved: somebody else has changed the same place in this page since you opened it. Below you see both. Take over from theirs what should stay, and save again: then your text replaces theirs."
            )
        ],
        status=409,
        theirs=page,
        since=since,
        lines=compare_lines(base.text if base else "", page.text),
        base=base,
    )


@require_POST
@transaction.atomic
def protect(request, pk, key=None):
    """Called by the checkbox itself."""
    wiki = open_wiki(request.user, key)
    wiki.require_manage()
    services.set_protected(wiki.page(pk), request.POST.get("protected") == "1")
    return HttpResponse(status=204)


@require_POST
def delete(request, pk, key=None):
    try:
        with transaction.atomic():
            wiki = open_wiki(request.user, key)
            wiki.require_manage()
            page = wiki.page(pk)
            title, above = page.title, page.parent
            services.delete_page(page)
    except Refused as refusal:
        return _page(request, wiki, pk, reasons=[reason for _, reason in refusal.reasons])
    messages.success(request, say("The page “{title}” is deleted.", title=title))
    return redirect(wiki.page_address(above) if above else wiki.address("wiki"))


@require_safe
def book(request, pk, key=None):
    """The page and everything under it as one long page"""
    wiki = open_wiki(request.user, key)
    top = wiki.page(pk)
    pages = list(wiki.pages().prefetch_related("files"))
    showing = Showing(wiki, headings_from=2)  # above them are the titles of the pages
    chapters = [
        {"page": one, "depth": min(depth, 5), "html": showing.page(one)}
        for one, depth in in_order(pages, top)
    ]
    return _render(request, wiki, "book", {"page": top, "chapters": chapters})


# Files


def add_file(request, pk, key=None):
    wiki = open_wiki(request.user, key)
    page = wiki.page(pk)
    if request.method != "POST":
        return redirect(wiki.page_address(page))
    wiki.require_change(page)
    form = FileForm(request.POST, request.FILES)
    if not form.is_valid():
        return _page(request, wiki, pk, reasons=form.reasons())
    new = NewFile(form.cleaned_data["file"])
    try:
        with transaction.atomic():
            wiki = open_wiki(request.user, key)  # it can be different by now
            page = wiki.page(pk)
            wiki.require_change(page)
            services.add_file(page, request.user, new)
    except Refused as refusal:
        return _page(request, wiki, pk, reasons=[reason for _, reason in refusal.reasons])
    except BaseException:
        new.throw_away()
        raise
    return redirect(f"{wiki.page_address(page)}#files")


@require_safe
def file(request, pk, file, key=None):
    page = open_wiki(request.user, key).page(pk)
    found = get_object_or_404(PageFile, page=page, pk=file)
    try:
        content = found.file.open("rb")
    except FileNotFoundError:
        raise Http404 from None
    # Only pictures are shown, everything else is saved: a file could contain a page with scripts.
    answer = FileResponse(
        content,
        as_attachment=not found.picture_type,
        filename=found.name,
        content_type=found.picture_type or "application/octet-stream",
    )
    # An SVG file can contain scripts, too; they don't run even when somebody opens this address.
    answer["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    return answer


@require_POST
@transaction.atomic
def remove_file(request, pk, file, key=None):
    wiki = open_wiki(request.user, key)
    page = wiki.page(pk)
    wiki.require_change(page)
    services.remove_file(get_object_or_404(PageFile, page=page, pk=file))
    return redirect(f"{wiki.page_address(page)}#files")


# Versions


@require_safe
def versions(request, pk, key=None):
    wiki = open_wiki(request.user, key)
    return _versions(request, wiki, wiki.page(pk))


def _versions(request, wiki, page, reasons=()):
    return _render(
        request,
        wiki,
        "versions",
        {
            "page": page,
            "versions": page.versions.select_related("user").defer("text"),
            "may_change": wiki.may_change(page),
            "reasons": reasons,
        },
        status=422 if reasons else 200,
    )


@require_safe
def version(request, pk, number, key=None):
    wiki = open_wiki(request.user, key)
    page = wiki.page(pk)
    version = get_object_or_404(page.versions.select_related("user", "parent"), number=number)
    return _render(
        request,
        wiki,
        "version",
        {
            "page": page,
            "version": version,
            "html": Showing(wiki).page(page, version.text),
            "may_change": wiki.may_change(page),
        },
    )


@require_POST
@transaction.atomic
def bring_back(request, pk, number, key=None):
    wiki = open_wiki(request.user, key)
    page = wiki.page(pk)
    wiki.require_change(page)
    services.bring_back(wiki, page, get_object_or_404(page.versions, number=number))
    messages.success(
        request,
        say(
            "The text of version {number} is back. That is version {version}.",
            number=number,
            version=page.version,
        ),
    )
    return redirect(wiki.page_address(page))


@require_safe
def compare(request, pk, key=None):
    """Always from the older to the newer one, whichever was chosen first."""
    wiki = open_wiki(request.user, key)
    page = wiki.page(pk)
    form = CompareForm(request.GET)
    numbers = sorted(form.cleaned_data.values()) if form.is_valid() else []
    if len(set(numbers)) != 2:
        return _versions(request, wiki, page, [say("Choose two different versions to compare.")])
    old, new = (
        get_object_or_404(page.versions.select_related("user", "parent"), number=number)
        for number in numbers
    )
    return _render(
        request,
        wiki,
        "compare",
        {"page": page, "old": old, "new": new, "lines": compare_lines(old.text, new.text)},
    )
