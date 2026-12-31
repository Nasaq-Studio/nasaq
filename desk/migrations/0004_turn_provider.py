from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("desk", "0003_turn")]
    operations = [
        migrations.AddField(
            model_name="turn",
            name="provider",
            field=models.CharField(default="qwen", max_length=16),
        ),
        migrations.AddField(
            model_name="turn",
            name="shared_notes",
            field=models.BooleanField(default=False),
        ),
    ]
