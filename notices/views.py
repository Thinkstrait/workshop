from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from inbox.forms import ProjectField
from people.views import require_admin
from projects.models import LISTED, Project
from workshop.forms import BaseForm, LongTextField
from workshop.says import later

from .models import Notice, Seen

LONGEST = 5000


class NoticeForm(BaseForm):
    text = LongTextField(
        label=later("Text"),
        rows=3,
        max_length=LONGEST,
        error_messages={
            "required": later("Write something first."),
            "max_length": later("Text: at most {LONGEST} characters, please.", LONGEST=LONGEST),
        },
    )
    to_project = ProjectField(later("— everybody —"), label=later("For the members of the project"))

    def __init__(self, data=None):
        super().__init__(data)
        self.fields["to_project"].offer(Project.objects.filter(LISTED))


def notices(request):
    require_admin(request.user)
    form = NoticeForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        values = form.cleaned_data
        Notice.objects.create(
            text=values["text"], project=values["to_project"], author=request.user
        )
        return redirect("notices")
    return render(
        request,
        "notices/notices.html",
        {
            "form": form,
            "all_notices": Notice.objects.select_related("project", "author"),
            "reasons": form.reasons(),
        },
        status=422 if form.errors else 200,
    )


@require_POST
def remove(request, pk):
    require_admin(request.user)
    Notice.objects.filter(pk=pk).delete()
    return redirect("notices")


@require_POST
def seen(request, pk):
    """Without JavaScript the page is loaded again, otherwise app.js only takes the notice away."""
    with transaction.atomic():
        notice = Notice.objects.waiting_for(request.user).filter(pk=pk).first()
        if notice:  # otherwise it was clicked away in another window, or is gone
            Seen.objects.create(notice=notice, user=request.user)
    if request.headers.get("X-In-Place"):
        return HttpResponse(status=204)
    page = request.POST.get("next", "")
    return redirect(page if url_has_allowed_host_and_scheme(page, None) else "/")
