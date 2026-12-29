from django.db import migrations

STATUSES = [
    ("new", False),
    ("in progress", False),
    ("waiting", False),
    ("done", True),
    ("cancelled", True),
]


def add(apps, schema_editor):
    """Their numbers are those in custom.models.Status."""
    for position, (name, closed) in enumerate(STATUSES):
        apps.get_model("custom", "Status").objects.create(
            pk=position + 1, name=name, closed=closed, position=position
        )


class Migration(migrations.Migration):
    dependencies = [("custom", "0003_statuses_and_steps")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
