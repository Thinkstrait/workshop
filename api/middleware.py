"""The door for other programs: everything below /api/ is only for keys. Nobody gets in there because
they are signed in in the browser, and every answer is JSON."""

import re

from django.http import JsonResponse

from . import usage
from .models import Key, digest_of

LEFT = "X-Requests-Left"
SENTENCES = {
    400: "This request can't be understood.",
    403: "This isn't allowed.",
    404: "This doesn't exist, or you can't see it.",
    405: "This address can't be used in this way.",
    500: "Something went wrong here. It isn't your fault.",
}


def error(sentence, status, field=None):
    content = {"error": sentence}
    if field:
        content["field"] = field
    return JsonResponse(content, status=status)


def is_api(request):
    return request.path_info.startswith("/api/")


class Keys:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not is_api(request):
            return self.get_response(request)
        key, why = _key_of(request)
        if not key:
            answer = error(why, 401)
            answer["WWW-Authenticate"] = 'Bearer realm="api"'
            answer[LEFT] = "0"
            return answer
        left, wait = usage.count(key)
        if wait:
            answer = error(
                f"More than {usage.MOST} requests in one minute. "
                f"The next one is possible in {wait} seconds.",
                429,
            )
            answer["Retry-After"] = str(wait)
        else:
            request.user, request.api_key = key.owner, key
            if key.limited:
                request.user.limited_to = frozenset(key.projects.values_list("pk", flat=True))
            answer = self.get_response(request)
            if answer.status_code >= 400 and not isinstance(answer, JsonResponse):
                status = answer.status_code
                answer.close()
                answer = error(
                    SENTENCES.get(status, SENTENCES[500 if status > 499 else 400]), status
                )
        answer[LEFT] = str(left)
        return answer


def _key_of(request):
    """The key, or None and why not"""
    given = request.headers.get("Authorization", "")
    match = re.fullmatch(r"\s*Bearer\s+(\S+)\s*", given, re.IGNORECASE)
    if not match:
        return None, "Send a key in the header “Authorization: Bearer <key>”."
    found = Key.objects.valid().filter(digest=digest_of(match[1])).select_related("owner").first()
    if not found:
        return None, "There is no such key, or it isn't valid any more."
    return found, ""
