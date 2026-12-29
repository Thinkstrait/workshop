import zipfile

from django import forms
from django.contrib import messages
from django.http import StreamingHttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_safe

from people.views import require_admin
from projects.access import open_project
from projects.forms import KeyField
from projects.models import Project
from workshop.forms import BaseForm, text_field
from workshop.says import in_english, later, say

from .bring import bring_in as bring
from .bring import data_in
from .rows import Damaged
from .take import data_of, pieces


def _open(request, key):
    project, rights = open_project(request.user, key)
    rights.require_reads_all()  # everything is in it, also what only managers see
    return project, rights


@require_safe
def take_out(request, key):
    project, rights = _open(request, key)
    return render(request, "transfer/take_out.html", {"project": project, "rights": rights})


@require_safe
@in_english
def zip_file(request, key):
    project, _ = _open(request, key)
    data, files = data_of(project)
    answer = StreamingHttpResponse(pieces(project, data, files), content_type="application/zip")
    name = f"{project.key} {timezone.localdate().isoformat()}.zip"
    answer["Content-Disposition"] = content_disposition_header(True, name)
    answer["X-Accel-Buffering"] = "no"
    return answer


class BringForm(BaseForm):
    file = forms.FileField(
        label=later("ZIP file"),
        max_length=255,
        help_text=later("From the page “Take out” of a project, here or on another server."),
        error_messages={
            "required": later("Choose a file first."),
            "empty": later("The file is empty."),
            "max_length": later("The name of the file is too long."),
        },
    )
    key = KeyField()
    name = text_field(later("Name"), help_text=later("Empty: as in the file."))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["key"].required = False
        self.fields["key"].help_text = say("Short, in capitals, like HALL. Empty: as in the file.")

    def clean(self):
        """Opens the file, and takes from it what isn't filled in."""
        values = super().clean()
        if self.errors:
            return values
        try:
            self.archive = zipfile.ZipFile(values["file"])
            self.found = data_in(self.archive)
        except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
            self.add_error("file", say("This isn't a ZIP file."))
            return values
        except Damaged as why:
            self.add_error("file", str(why))
            return values
        given = self.found["project"]
        for name in ("key", "name"):
            if not values.get(name):
                try:
                    values[name] = self.fields[name].clean(str(given[name]))
                except forms.ValidationError:
                    self.add_error(
                        name,
                        say("The {name} in the file isn't possible here. Enter one.", name=name),
                    )
        key = values.get("key")
        if key and Project.objects.filter(key=key).exists():
            self.add_error(
                "key",
                say("There is already a project with the key {key}. Enter another one.", key=key),
            )
        if not self.errors and not values["name"]:
            self.add_error("name", say("A project needs a name."))
        return values


def bring_in(request):
    require_admin(request.user)
    form = BringForm(request.POST, request.FILES) if request.method == "POST" else BringForm()
    if request.method == "POST" and form.is_valid():
        values = form.cleaned_data
        try:
            project, notes = bring(
                form.archive, form.found, values["key"], values["name"], request.user
            )
        except Damaged as why:
            form.add_error("file", str(why))
        else:
            messages.success(request, say("{project} is brought in.", project=project))
            for note in notes:
                messages.info(request, note)
            return redirect("project", project.key)
    return render(
        request,
        "transfer/bring_in.html",
        {"form": form, "reasons": form.reasons()},
        status=422 if form.errors else 200,
    )
