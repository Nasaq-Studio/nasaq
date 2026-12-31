from django.db import migrations, models


def keep_retired_text_out(apps, schema_editor):
    # Earlier versions cannot tell an added note from a retired one. Start fresh.
    apps.get_model("desk", "Project").objects.update(
        context_version=models.F("memory_version")
    )


class Migration(migrations.Migration):
    dependencies = [("desk", "0004_turn_provider")]
    operations = [
        migrations.AddField(
            model_name="project",
            name="context_version",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunPython(keep_retired_text_out, migrations.RunPython.noop),
    ]
