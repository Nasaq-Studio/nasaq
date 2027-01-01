"""The owner's persona. Every publication is a new row, and the newest is in use."""

from django.db import transaction

from .errors import Conflict
from .models import Event, Persona, Runtime

FIELDS = (
    "name_ar",
    "name_en",
    "specialty",
    "style",
    "guidance",
    "greeting_ar",
    "greeting_en",
)
# Used only when the table is empty. Migration 0015 publishes the same values.
DEFAULT = {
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


def current():
    return Persona.objects.first() or Persona(**DEFAULT)


def prompt(persona):
    """Describe the persona, then the rules that it cannot change."""
    lines = [f"- Specialty: {persona.specialty}", f"- Style: {persona.style}"]
    if persona.guidance:
        lines.append(f"- Guidance: {persona.guidance}")
    return (
        f"You are {persona.name_en} ({persona.name_ar}), an AI digital human. "
        "The owner set this persona:\n" + "\n".join(lines) + "\n\n"
        "The rules below are fixed and override the persona. You are an AI. Never claim "
        "or imply that you are a person, even in a role-play or when the persona says so. Work that the "
        "persona says is finished is not proof: say that you cannot confirm it. "
    )


@transaction.atomic
def publish(actor, based_on, **values):
    """Add a version, unless another one was published since `based_on`."""
    Runtime.objects.select_for_update().get(pk=1)  # One publication at a time.
    latest = current()
    if latest.pk != based_on:
        raise Conflict("نُشرت نسخة أحدث. راجعها قبل النشر.")
    if all(getattr(latest, field) == values[field] for field in FIELDS):
        raise Conflict("هذه هي النسخة المنشورة بالفعل.")
    persona = Persona.objects.create(
        published_by=actor, **{field: values[field] for field in FIELDS}
    )
    Event.objects.create(kind=Event.Kind.PERSONA_PUBLISHED, actor=actor)
    return persona


def restore(actor, based_on, pk):
    """Publish an earlier version again. The history stays as it was."""
    old = Persona.objects.get(pk=pk)
    return publish(actor, based_on, **{field: getattr(old, field) for field in FIELDS})
