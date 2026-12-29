from django.contrib import auth, messages
from django.db import transaction
from django.http import StreamingHttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_POST, require_safe

from people.forms import DeleteForm
from people.models import User
from people.security_views import confirmed, security_page
from people.views import people_page, require_admin
from protocol.book import note
from protocol.models import Kind as Entry
from tasks.services import Refused
from transfer.take import as_json, zip_pieces
from workshop.says import in_english, say

from . import leaving
from .mine import data_of, readme_of


@require_safe
@in_english
def my_data(request):
    person = request.user
    with transaction.atomic():
        note(Entry.PERSONAL, person, say("Loaded all data about {person}", person=person))
        data, files = data_of(person)
    today = timezone.localdate()
    texts = [("README.txt", readme_of(person, today))]
    texts += [(name, as_json(some)) for name, some in sorted(data.items())]
    answer = StreamingHttpResponse(zip_pieces(texts, files), content_type="application/zip")
    answer["Content-Disposition"] = content_disposition_header(
        True, f"my data {today.isoformat()}.zip"
    )
    answer["X-Accel-Buffering"] = "no"
    return answer


@require_POST
def delete_own(request):
    form = DeleteForm(request.POST)
    if not confirmed(request.user, form, "password_to_delete"):
        return security_page(request, {"delete_form": form})
    try:
        _delete(request.user.pk, None)
    except Refused as refusal:
        return security_page(request, reasons=[reason for _, reason in refusal.reasons])
    auth.logout(request)
    messages.success(request, say("Your account is deleted."))
    return redirect("login")


@require_POST
def delete_account(request, pk):
    require_admin(request.user)
    person = get_object_or_404(User.objects.with_account(), pk=pk)
    name = person.name
    try:
        _delete(pk, request.user)
    except Refused as refusal:
        return people_page(request, [reason for _, reason in refusal.reasons])
    messages.success(
        request,
        say(
            "The account of {name} is deleted. It is called “{new}” everywhere now.",
            name=name,
            new=leaving.new_name(person),
        ),
    )
    return redirect("people")


def _delete(pk, actor):
    """actor: None if it is the person"""
    with transaction.atomic():
        person = get_object_or_404(User.objects.with_account(), pk=pk)
        leaving.delete(person, actor or person)
    leaving.clean_up()
