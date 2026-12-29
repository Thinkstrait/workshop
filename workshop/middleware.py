from django.conf import settings
from django.db import OperationalError, transaction
from django.utils.cache import add_never_cache_headers

from inbox import daily


class AsBroughtIn:
    """When a backup is brought in (see backups.bringing), its secret key takes the place of the one
    that all processes of the server have read when they started."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.seen = _secret_file()

    def __call__(self, request):
        now = _secret_file()
        if now != self.seen:
            read_secret_again()
            self.seen = now
        return self.get_response(request)


def _secret_file():
    there = (settings.DATA_DIR / "secret_key").stat()
    return there.st_ino, there.st_mtime_ns


def read_secret_again():
    settings.SECRET_KEY = (settings.DATA_DIR / "secret_key").read_text().strip()
    daily._done = None  # what was done in the empty database doesn't count


class PrivatePages:
    """Pages are never kept by the browser: after signing out, "back" shows nothing,
    and going back to a task always loads its current state."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        add_never_cache_headers(response)
        response.headers.setdefault(
            "Content-Security-Policy",
            # People can show pictures from other places in their texts, but nothing else.
            "default-src 'self'; img-src 'self' data: https: http:; object-src 'none'; base-uri 'none'; "
            "form-action 'self'; frame-ancestors 'none'",
        )
        return response


class OwnChangesFirst:
    """Somebody who drops a card and opens another page at once must find the card where they
    dropped it. As long as board.js is saving there is this cookie, and then a page waits until
    whoever writes at the moment is ready."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "GET" and "saving" in request.COOKIES:
            try:
                with transaction.atomic():  # takes the write lock, see settings.DATABASES
                    pass
            except OperationalError:
                pass  # after a long time; better an old page than none
        return self.get_response(request)
