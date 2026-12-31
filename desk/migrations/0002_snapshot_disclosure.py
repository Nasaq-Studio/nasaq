from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("desk", "0001_initial")]
    operations = [
        migrations.AddField(
            model_name="draft",
            name="disclosure",
            field=models.CharField(
                max_length=240,
                default="أنا نَسَق، نظام ذكاء اصطناعي يعمل بإشراف بشري.",
            ),
            preserve_default=False,
        )
    ]
