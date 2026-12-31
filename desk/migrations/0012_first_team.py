from django.db import migrations

AGENTS = [
    (
        "الكاتب",
        "يكتب الأدلة والتوثيق ونصوص المواقع.",
        "اكتب نصًا واضحًا ومرتبًا يستطيع القارئ تنفيذه. استخدم خطوات مرقمة عند شرح "
        "إجراء. لا تخترع أسماء أو روابط أو أرقامًا، وضع مكان كل معلومة ناقصة علامة "
        "واضحة بين قوسين مربعين.",
    ),
    (
        "المختبِر",
        "يكتب اختبارات القبول ويراجع اكتمال المتطلبات.",
        "اكتب اختبارات قبول يستطيع شخص تنفيذها. اذكر لكل اختبار الخطوات والنتيجة "
        "المتوقعة. غطِّ الحالة الناجحة وأهم حالات الخطأ. لا تقل إن اختبارًا نجح، "
        "لأنك لا تنفذ شيئًا.",
    ),
    (
        "الناقد",
        "يراجع نصًا مكتوبًا ويحدد مشكلاته.",
        "راجع النص المعطى لك. اذكر المشكلات المؤثرة فقط، من الأهم إلى الأقل، ومع كل "
        "مشكلة موضعها واقتراح إصلاحها. إذا لم تجد مشكلة مهمة فقل ذلك.",
    ),
]


def first_team(apps, schema_editor):
    """Offer three disabled roles without a model. Nothing runs until the owner acts."""
    apps.get_model("desk", "Orchestrator").objects.get_or_create(pk=1)
    Agent = apps.get_model("desk", "Agent")
    for name, summary, instructions in AGENTS:
        Agent.objects.create(name=name, summary=summary, instructions=instructions)


class Migration(migrations.Migration):
    dependencies = [("desk", "0011_team")]
    operations = [migrations.RunPython(first_team, migrations.RunPython.noop)]
