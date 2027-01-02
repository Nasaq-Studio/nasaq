"""Which voice reads each language, and which text may leave this device for it.

A provider's voice receives the text that it reads. Everything that it may not
receive is read by the voice on this device: Piper for Arabic, the browser for English.
"""

from dataclasses import dataclass

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import gateway, identity, providers, speech
from .adapters import ProviderError
from .errors import Conflict
from .gemini_voices import EGYPTIAN, LABELS
from .models import Event, ModelEntry, Provider, Turn, Voice
from .vault import VaultError

MAX_WHOLE = 5000  # Characters of one reply read at once.
# Google's paid price is about this much. The owner corrects it on the voice's page.
GEMINI_PRICE = 35_000_000  # Micro-USD per million characters.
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
        Q(identifier__startswith=f"{language}-")
        | Q(provider__kind=Provider.Kind.GEMINI_SPEECH)
    )
    ids = [
        entry.pk
        for entry in rows
        if entry.provider.is_speech and (providers.usable(entry) or entry == current)
    ]
    return rows.filter(pk__in=ids).order_by("provider__name", "identifier")


def _gemini(pk):
    return Provider.objects.filter(pk=pk, kind=Provider.Kind.GEMINI_SPEECH).first()


def value_of(entry):
    """How a form names a voice. Listening adds an entry, and must not change this."""
    if entry and entry.provider.reads_whole and entry.identifier in LABELS:
        return f"{entry.provider_id}:{entry.identifier}"
    return str(entry.pk) if entry else ""


def offered(language, current=None):
    """`(provider, group, [(value, label)])` for the persona's page.

    Google's voices read both languages. They are listed before they have an entry.
    """
    found = []
    entries = list(choices(language, current))
    for provider in Provider.objects.filter(enabled=True).order_by("name"):
        if not provider.reads_whole or providers.missing_key(provider):
            continue
        known = {entry.identifier: entry for entry in provider.models.all()}
        for group, rows in EGYPTIAN:
            options = []
            for name, label in rows:
                entry = known.get(name)
                shown = entry.label if entry and entry.label else label
                options.append((f"{provider.pk}:{name}", shown))
            found.append((provider.name, group, options))
    listed = {value for _, _, options in found for value, _ in options}
    others = {}
    for entry in entries:
        if value_of(entry) not in listed:
            rows = others.setdefault(entry.provider.name, [])
            rows.append((value_of(entry), str(entry)))
    return found + [(name, "", options) for name, options in others.items()]


def entry_for(value):
    """The entry behind a value from `offered`. Adds one of Google's, still disabled."""
    if not value:
        return None
    pk, _, name = value.partition(":")
    if not name:
        return ModelEntry.objects.select_related("provider").get(pk=pk)
    provider = _gemini(pk)
    if provider is None or name not in LABELS:
        raise Conflict("الصوت ده مش موجود.")
    priced = provider.models.exclude(input_price=None).order_by("-priced_at").first()
    entry, _ = ModelEntry.objects.select_related("provider").get_or_create(
        provider=provider,
        identifier=name,
        defaults={
            "label": LABELS[name],
            "input_price": priced.input_price if priced else GEMINI_PRICE,
            "output_price": 0,
            "priced_at": priced.priced_at if priced else timezone.now(),
        },
    )
    return entry


@transaction.atomic
def choose(actor, language, value, speed):
    """Save a choice of the persona's page. Choosing one of Google's turns it on."""
    entry = entry_for(value)
    if entry and entry.provider.reads_whole and not entry.enabled:
        entry.enabled = True
        entry.save(update_fields=["enabled"])
    return save(actor, language, entry, speed)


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


def recite(text, language, turn_id=None):
    """Read a whole reply with a voice that takes one: `(sound, source)`.

    Without sound, the browser asks for one phrase at a time instead.
    """
    text = text.strip()
    entry = active(chosen()[language])
    if not entry or not entry.provider.reads_whole:
        return None, ""
    if not text or len(text) > MAX_WHOLE or not any(c.isalnum() for c in text):
        return None, "failed"
    turn = Turn.objects.filter(pk=turn_id).first() if turn_id else None
    if not may_leave(text, turn, entry.provider):
        return None, "private"
    if cache.get(_resting(entry)):
        return None, "failed"
    try:
        speed = chosen()[language].speed
        return gateway.read_aloud(entry, _plain(text), speed), "provider"
    except (ProviderError, VaultError, Conflict) as exc:
        _rest(entry, exc)
        return None, "failed"


def _plain(text):
    return text.translate(str.maketrans("", "", "*#_`"))


def _rest(entry, exc):
    if getattr(exc, "code", "") not in gateway.NOT_SENT:
        cache.set(_resting(entry), True, REST)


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
        elif entry.provider.reads_whole or cache.get(_resting(entry)):
            source = "failed"  # `recite` has already tried a voice that reads it whole.
        else:
            try:
                sound = gateway.speak(entry, _plain(text), row.speed).data
                return Spoken(sound, "provider")
            except (ProviderError, VaultError, Conflict) as exc:
                source = "failed"
                _rest(entry, exc)
    return Spoken(speech.synthesize(text) if language == "ar" else None, source)
