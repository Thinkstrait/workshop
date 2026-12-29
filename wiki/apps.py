from django.apps import AppConfig


class WikiConfig(AppConfig):
    name = "wiki"

    def ready(self):
        from django.db.models.signals import post_save

        from tasks.models import Comment, Task

        from .links import note_comment, note_task

        # However a task or a comment is written, its links are known afterwards.
        post_save.connect(note_task, sender=Task)
        post_save.connect(note_comment, sender=Comment)
