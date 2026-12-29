from django.apps import AppConfig


class WorkshopConfig(AppConfig):
    name = "workshop"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in, user_logged_out
        from django.db.backends.signals import connection_created

        from people.signing import forget, remember
        from protocol.watching import watch

        from .language import take_over
        from .search import teach_sqlite_unicode

        user_logged_in.connect(take_over)
        user_logged_in.connect(remember)
        user_logged_out.connect(forget)
        connection_created.connect(teach_sqlite_unicode)
        watch()
