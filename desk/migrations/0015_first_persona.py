from django.db import migrations

# The identity that was fixed in the code until now.
PERSONA = {
    "name_ar": "نَسَق",
    "name_en": "Nasaq",
    "specialty": "توثيق البرمجيات وإعداد اختبارات القبول",
    "style": "دافئ ودقيق وطبيعي. لغة مباشرة وأسئلة محددة.",
    "greeting_ar": (
        "أهلاً، أنا نَسَق، مساعدك بالذكاء الاصطناعي. تقدر تكلمني أو تكتب لي. أقدر أحفظ "
        "ملاحظاتك، وأجهز مسودة، وأقول لك بشتغل على إيه."
    ),
    "greeting_en": (
        "Hi, I’m Nasaq, your AI. Talk to me or type a message. I can remember project "
        "notes, prepare a draft, or tell you what I’m working on."
    ),
}


def first_persona(apps, schema_editor):
    Persona = apps.get_model("desk", "Persona")
    if not Persona.objects.exists():
        Persona.objects.create(**PERSONA)


class Migration(migrations.Migration):
    dependencies = [("desk", "0014_persona")]
    operations = [migrations.RunPython(first_persona, migrations.RunPython.noop)]
