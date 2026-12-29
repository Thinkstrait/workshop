from django.db import migrations


def add(apps, schema_editor):
    TaskType = apps.get_model("custom", "TaskType")
    for position, name in enumerate(["Task", "Defect", "Purchase"]):
        TaskType.objects.create(name=name, position=position)


class Migration(migrations.Migration):
    dependencies = [("custom", "0001_initial")]
    operations = [migrations.RunPython(add, migrations.RunPython.noop)]
