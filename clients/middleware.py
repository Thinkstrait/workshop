from django.http import Http404

# The beginnings of the addresses that are for clients, as in workshop.urls
OPEN = ("client", "invitation", "form", "report", "screen", "security", "password")
OTHERS = {"home", "login", "logout", "api-help", "language"}


class ClientsStayOutside:
    """For a client, everything but their own pages doesn't exist. Projects are hidden from them
    anyway, see projects.access; this is for all pages that have nothing to do with a project, also
    those that are added later."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, args, kwargs):
        if not request.user.is_authenticated or request.user.is_staff:
            return
        match = request.resolver_match
        if match.route.split("/")[0] not in OPEN and match.url_name not in OTHERS:
            raise Http404
