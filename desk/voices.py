"""Which voice reads each language, and which text may leave this device for it.

A provider's voice receives the text that it reads. Everything that it may not
receive is read by the voice on this device: Piper for Arabic, the browser for English.
"""

from dataclasses import dataclass

from django.core.cache import cache
from django.db import transaction

from . import gateway, identity, providers, speech
from .adapters import ProviderError
from .errors import Conflict
from .models import Event, ModelEntry, Turn, Voice
from .vault import VaultError

REST = 60  # After a failure, seconds without trying the provider again.

# Spoken by the studio itself. They hold no project data.
LINES = {
    "drafted": {
        "ar": "حفظت مسودة لمراجعتك.",
        "en": "I saved a draft for your review.",
    },
    "ready": {
        "ar": "المسودة جاهزة لمراجعتك.",
        "en": "A draft is now waiting for your review.",
    },
}


@dataclass(frozen=True)
class Spoken:
    audio: bytes | None  # None when the browser has to read it.
    source: str  # "provider", "device", "private" or "failed"


def sample(language):
    persona = identity.current()
    if language == "ar":
        return f"أهلاً بك، أنا {persona.name_ar}. كيف يمكنني مساعدتك اليوم؟"
    return f"Hello, I’m {persona.name_en}. How can I help you today?"


def lines():
    """Text that the studio may speak without a reply, by use and language."""
    samples = {language: sample(language) for language, _ in Voice.LANGUAGES}
    return LINES | {"sample": samples}


def chosen():
    rows = {
        row.language: row for row in Voice.objects.select_related("entry__provider")
    }
    return {code: rows.get(code) or Voice(language=code) for code, _ in Voice.LANGUAGES}


def active(row):
    return row.entry if row.entry and providers.usable(row.entry) else None


def titles():
    """What the studio shows. Empty for the voice on this device."""
    names = {}
    for code, row in chosen().items():
        entry = active(row)
        names[code] = entry.title if entry else ""
    return names


def choices(language, current=None):
    """Enabled voices of this language, and the current one so saving keeps it."""
    rows = ModelEntry.objects.select_related("provider").filter(
        identifier__startswith=f"{language}-"
    )
    ids = [
        entry.pk
        for entry in rows
        if entry.provider.is_speech and (providers.usable(entry) or entry == current)
    ]
    return rows.filter(pk__in=ids).order_by("provider__name", "identifier")


@transaction.atomic
def save(actor, language, entry, speed):
    if entry:
        # The caller's copy may be stale.
        entry = ModelEntry.objects.select_related("provider").get(pk=entry.pk)
        if not (entry.provider.is_speech and providers.usable(entry)):
            raise Conflict("فعّل البروفايدر والصوت قبل اختياره.")
        cache.delete(_resting(entry))
    row, _ = Voice.objects.update_or_create(
        language=language, defaults={"entry": entry, "speed": speed}
    )
    Event.objects.create(
        kind=Event.Kind.VOICE_CHANGED,
        provider=entry.provider if entry else None,
        actor=actor,
    )
    return row


def _resting(entry):
    return f"voice-rest:{entry.pk}"


def may_leave(text, turn, provider):
    """Decide from the stored reply, not from what the browser says about it."""
    if turn is None:
        persona = identity.current()
        known = [persona.greeting_ar, persona.greeting_en]
        known += [line for pair in lines().values() for line in pair.values()]
        return any(text in line for line in known)
    if text not in turn.reply or turn.on_device:
        return False
    # A reply without a model is the project's own data, such as its queue.
    return provider.share_notes or bool(turn.source and not turn.shared_notes)


def say(text, language, turn_id=None):
    """Read one phrase of a reply. Raises SpeechError when the local voice cannot."""
    text = text.strip()
    if not 1 <= len(text) <= speech.MAX_PHRASE or not any(c.isalnum() for c in text):
        raise speech.SpeechError("invalid")
    row = chosen()[language]
    source = "device"
    if entry := active(row):
        turn = Turn.objects.filter(pk=turn_id).first() if turn_id else None
        if not may_leave(text, turn, entry.provider):
            source = "private"
        elif cache.get(_resting(entry)):
            source = "failed"
        else:
            try:
                plain = text.translate(str.maketrans("", "", "*#_`"))
                return Spoken(gateway.speak(entry, plain, row.speed).data, "provider")
            except (ProviderError, VaultError, Conflict) as exc:
                source = "failed"
                if getattr(exc, "code", "") not in gateway.NOT_SENT:
                    cache.set(_resting(entry), True, REST)
    return Spoken(speech.synthesize(text) if language == "ar" else None, source)
