import time

from .daily import by_itself, log

PAUSE = 60  # seconds until the next attempt when something went wrong


class DailyWork:
    """The first page that a signed-in person opens on a day does the work of the day before it is
    shown. If that fails, the page is shown all the same."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.not_before = 0

    def __call__(self, request):
        if time.monotonic() >= self.not_before and request.user.is_authenticated:
            try:
                by_itself()
            except Exception:
                self.not_before = time.monotonic() + PAUSE
                log.exception("The daily work has failed.")
        return self.get_response(request)
