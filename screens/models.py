from secrets import token_urlsafe

from django.conf import settings
from django.db import models
from django.utils import timezone

from boards.models import Board
from dashboards.models import Dashboard
from tables.models import SavedTable
from workshop.says import later

DASHBOARD = later("Dashboard")  # its name, as everybody has only one


def new_secret():
    return token_urlsafe(24)


def _shows(model):
    return models.ForeignKey(model, null=True, on_delete=models.CASCADE, related_name="screens")


class Screen(models.Model):
    """One table, board or dashboard that anybody can look at who knows the address, for example a
    screen in the hall. It shows what its owner sees at that moment, and nothing can be done there."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="screens"
    )
    secret = models.CharField(max_length=64, unique=True, default=new_secret)
    # One of these
    table = _shows(SavedTable)
    board = _shows(Board)
    dashboard = _shows(Dashboard)
    made_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["pk"]

    @property
    def kind(self):
        return "table" if self.table_id else "board" if self.board_id else "dashboard"

    @property
    def name(self):
        return str(self.table or self.board or "") or DASHBOARD
