from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("desk", "0024_sites_required"),
    ]

    operations = [
        migrations.AlterField(
            model_name="move",
            name="kind",
            field=models.CharField(
                choices=[
                    ("click", "ضغط"),
                    ("fill", "كتابة"),
                    ("write", "تجهيز ملف"),
                    ("attach", "إرفاق ملف"),
                    ("back", "رجوع"),
                    ("watch", "متابعة صفحة"),
                    ("ask", "سؤال لك"),
                    ("code", "كود الدخول"),
                    ("finish", "إنهاء"),
                    ("told", "توجيه منك"),
                    ("confused", "رد غير مفهوم"),
                ],
                max_length=12,
            ),
        ),
    ]
