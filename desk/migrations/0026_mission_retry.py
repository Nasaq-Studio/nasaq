from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("desk", "0025_sign_in_codes")]

    operations = [
        migrations.AddField(
            model_name="mission",
            name="retry_at",
            field=models.DateTimeField(null=True),
        ),
        migrations.AddField(
            model_name="mission",
            name="tries",
            field=models.PositiveSmallIntegerField(default=0),
        ),
    ]
