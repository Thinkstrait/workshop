from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.contrib.messages.storage import default_storage
from django.db import transaction
from django.http import StreamingHttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_safe

from people.forms import BackupForm
from people.models import User
from people.views import require_admin, signup_page
from protocol.book import note, write_down
from protocol.models import Kind as Entry
from tasks.services import Refused
from workshop.says import in_english, say

from . import bringing, taking


@require_safe
def backup(request):
    require_admin(request.user)
    return render(request, "backups/backup.html")


@require_safe
@in_english
def backup_file(request):
    require_admin(request.user)
    with transaction.atomic():
        note(Entry.PERSONAL, request.user, say("Loaded a backup of everything"))
    write_down()  # so that this is in the backup as well
    answer = StreamingHttpResponse(taking.pieces(taking.take()), content_type="application/zip")
    name = f"Workshop {timezone.localtime():%Y-%m-%d %H-%M}.zip"
    answer["Content-Disposition"] = content_disposition_header(True, name)
    answer["X-Accel-Buffering"] = "no"
    return answer


@login_not_required
def bring_in(request):
    if request.method != "POST" or User.objects.exists():
        return redirect("signup")
    form = BackupForm(request.POST, request.FILES)
    if form.is_valid():
        try:
            bringing.bring_in(form.cleaned_data["backup"])
        except Refused as refusal:
            for _, reason in refusal.reasons:
                form.add_error("backup", reason)
        else:
            request._messages = default_storage(request)  # signs with the new secret key
            messages.success(request, say("Everything is as it was in the backup. Please sign in."))
            return redirect("login")
    return signup_page(request, backup_form=form)
