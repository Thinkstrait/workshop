from django.db import migrations


def add(apps, schema_editor):
    for name in ["planning", "craft", "travel", "site meeting"]:
        apps.get_model("hours", "WorkKind").objects.create(name=name)


class Migration(migrations.Migration):
    dependencies = [("hours", "0001_initial")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
