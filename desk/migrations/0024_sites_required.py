"""After every row has its site. It is separate because PostgreSQL does not change a
table that has rows waiting to be checked."""

import django.db.models.deletion
from django.db import migrations, models


def give_back(apps, schema_editor):
    """Before the earlier rule returns, which needs an account on the operator."""
    operators = apps.get_model("desk", "Operator").objects
    sites = apps.get_model("desk", "Site").objects.filter(active=True)
    site = sites.exclude(sealed_password="").exclude(username="").first()
    if site:
        operators.update(username=site.username, sealed_password=site.sealed_password)
    else:
        operators.update(enabled=False)


def require(name, related):
    return migrations.AlterField(
        model_name=name,
        name="site",
        field=models.ForeignKey(
            on_delete=django.db.models.deletion.PROTECT,
            related_name=related,
            to="desk.site",
        ),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("desk", "0023_sites"),
    ]

    operations = [
        require("mission", "missions"),
        require("permit", "permits"),
        require("routine", "routines"),
        require("watch", "watches"),
        migrations.RemoveConstraint("permit", "one_active_permit"),
        migrations.AddConstraint(
            model_name="permit",
            constraint=models.UniqueConstraint(
                condition=models.Q(("active", True)),
                fields=("site", "button", "path"),
                name="one_active_permit",
            ),
        ),
        migrations.RemoveConstraint("watch", "one_watch_for_a_page"),
        migrations.AddConstraint(
            model_name="watch",
            constraint=models.UniqueConstraint(
                condition=models.Q(("state", "ended"), _negated=True),
                fields=("site", "address"),
                name="one_watch_for_a_page",
            ),
        ),
        migrations.RemoveConstraint("operator", "enabled_operator_is_complete"),
        migrations.RunPython(migrations.RunPython.noop, give_back),
        migrations.RemoveField("operator", "username"),
        migrations.RemoveField("operator", "sealed_password"),
        migrations.AddConstraint(
            model_name="operator",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    ("enabled", False), ("primary__isnull", False), _connector="OR"
                ),
                name="enabled_operator_is_complete",
            ),
        ),
        migrations.AlterField(
            model_name="event",
            name="kind",
            field=models.CharField(
                choices=[
                    ("created", "إضافة مشروع"),
                    ("learned", "توثيق معلومة"),
                    ("retired", "استبعاد معلومة"),
                    ("received", "استلام طلب"),
                    ("drafted", "إنشاء مسودة"),
                    ("edited", "حفظ تعديل"),
                    ("accepted", "اعتماد داخلي"),
                    ("rejected", "رفض المسودة"),
                    ("refresh", "طلب إعادة الإعداد"),
                    ("failed", "توقف إعداد الطلب"),
                    ("paused", "إيقاف العامل مؤقتًا"),
                    ("resumed", "استئناف العامل"),
                    ("provider_added", "إضافة بروفايدر"),
                    ("provider_changed", "تعديل بروفايدر"),
                    ("provider_key", "تغيير مفتاح بروفايدر"),
                    ("provider_on", "تفعيل بروفايدر"),
                    ("provider_off", "تعطيل بروفايدر"),
                    ("model_changed", "تعديل موديل"),
                    ("route_changed", "تغيير الموديل المستخدم"),
                    ("agent_added", "إضافة Agent"),
                    ("agent_changed", "تعديل Agent"),
                    ("agent_on", "تفعيل Agent"),
                    ("agent_off", "تعطيل Agent"),
                    ("delegated", "توزيع الطلب على الفريق"),
                    ("continued", "استكمال عمل الفريق"),
                    ("cancelled", "إلغاء عمل الفريق"),
                    ("orchestrator_changed", "تعديل الـ Orchestrator"),
                    ("persona_published", "نشر شخصية"),
                    ("suggester_changed", "تعديل اقتراح الملاحظات"),
                    ("voice_changed", "تغيير الصوت"),
                    ("operator_changed", "تعديل إعدادات المتصفح"),
                    ("mission_started", "بدء مهمة في المتصفح"),
                    ("move_approved", "موافقة على إرسال من المتصفح"),
                    ("move_refused", "رفض إرسال من المتصفح"),
                    ("move_permitted", "إرسال من المتصفح بإذن سابق"),
                    ("permit_added", "السماح بإرسال دون سؤال"),
                    ("permit_removed", "إلغاء الإرسال دون سؤال"),
                    ("routine_added", "إضافة موعد"),
                    ("routine_removed", "إلغاء موعد"),
                    ("watch_changed", "تعديل المتابعة"),
                    ("site_changed", "تعديل موقع وحسابه"),
                    ("inbox_changed", "تعديل الإيميل"),
                    ("look_asked", "طلب شكل من صورة"),
                    ("look_worn", "تغيير الشكل"),
                    ("look_removed", "حذف شكل وصورته"),
                ],
                max_length=20,
            ),
        ),
    ]
