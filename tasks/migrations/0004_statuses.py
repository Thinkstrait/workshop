import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def find_statuses(apps, schema_editor):
    """The status was a word, and how long a task had it follows from the history."""
    Task, Stay = apps.get_model("tasks", "Task"), apps.get_model("tasks", "Stay")
    statuses = {status.name: status for status in apps.get_model("custom", "Status").objects.all()}
    for task in Task.objects.all():
        Task.objects.filter(pk=task.pk).update(status=statuses[task.word])
        begins = [("new", task.created_at, task.created_by)]
        changes = task.changes.filter(field="status", own_field=None).order_by("pk")
        begins += [(change.new, change.at, change.user) for change in changes]
        for word, at, user in begins:
            Stay.objects.create(task=task, status=statuses[word], begin=at, user=user)


class Migration(migrations.Migration):
    dependencies = [
        ("custom", "0004_first_statuses"),
        ("tasks", "0003_own_types_and_fields"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AlterField(
            model_name="change",
            name="user",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name="Stay",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                ("begin", models.DateTimeField()),
                (
                    "status",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to="custom.status",
                    ),
                ),
                (
                    "task",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="stays",
                        to="tasks.task",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={"ordering": ["pk"]},
        ),
        migrations.RemoveConstraint(model_name="task", name="done_is_100_percent"),
        migrations.RenameField(model_name="task", old_name="status", new_name="word"),
        migrations.AddField(
            model_name="task",
            name="status",
            field=models.ForeignKey(
                default=1,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="custom.status",
            ),
        ),
        migrations.RunPython(find_statuses, migrations.RunPython.noop),
        migrations.RemoveField(model_name="task", name="word"),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.CheckConstraint(
                condition=models.Q(models.Q(("status", 4), _negated=True), ("percent", 100), _connector="OR"),
                name="done_is_100_percent",
            ),
        ),
    ]
