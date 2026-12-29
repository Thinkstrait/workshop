from datetime import timedelta

from .models import Sent

KEPT = timedelta(days=30)


def throw_away_sent(day):
    """What was sent long ago. day: today"""
    Sent.objects.filter(at__date__lt=day - KEPT).delete()
