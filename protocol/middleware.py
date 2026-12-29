from .book import acting, noted, write_down
from .looks import note_look


class WriteDown:
    """What was noted while a request was answered is in the file before the answer goes out."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        mark, nobody = noted.set(False), acting.set(None)
        try:
            response = self.get_response(request)
            note_look(request, response)
            if noted.get():
                write_down()
            return response
        finally:
            noted.reset(mark)
            acting.reset(nobody)
