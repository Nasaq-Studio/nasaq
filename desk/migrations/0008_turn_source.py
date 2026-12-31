from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("desk", "0007_model_output_default")]

    operations = [
        migrations.RenameField("turn", "provider", "source"),
        migrations.AlterField(
            "turn", "source", models.CharField(blank=True, max_length=200)
        ),
        migrations.AddField("turn", "on_device", models.BooleanField(default=False)),
        migrations.AddField("turn", "fallback", models.BooleanField(default=False)),
    ]
