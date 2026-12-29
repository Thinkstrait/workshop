import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "workshop.settings")
application = get_wsgi_application()

from hooks.sending import start_sending  # noqa: E402  only now everything is ready
from tables.sending import start_watching  # noqa: E402

start_watching()
start_sending()
