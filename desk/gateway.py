"""Connect a stored provider to its adapter. Never hold a transaction here."""

import re
from dataclasses import replace
from threading import BoundedSemaphore, Lock
from time import monotonic

from django.conf import settings
from django.utils import timezone

from nasaq.secrets import secret

from . import providers, usage
from .adapters import (
    AnthropicAdapter,
    Audio,
    AzureSpeechAdapter,
    DrawRequest,
    GeminiSpeechAdapter,
    OpenAICompatibleAdapter,
    ProviderError,
    Request,
    SpeechRequest,
    SubscriptionAdapter,
)
from .errors import Conflict
from .models import ModelEntry, Provider


def adapter_for(provider):
    if reason := providers.blocked_reason(provider):
        raise Conflict(reason)
    if provider.kind == Provider.Kind.ANTHROPIC:
        return AnthropicAdapter(providers.reveal_key(provider))
    if provider.kind == Provider.Kind.OPENAI_COMPATIBLE:
        return OpenAICompatibleAdapter(
            providers.reveal_key(provider), provider.base_url
        )
    if provider.kind == Provider.Kind.AZURE_SPEECH:
        return AzureSpeechAdapter(providers.reveal_key(provider), provider.base_url)
    if provider.kind == Provider.Kind.GEMINI_SPEECH:
        return GeminiSpeechAdapter(providers.reveal_key(provider))
    # blocked_reason has already refused subscriptions in production.
    if not settings.BRIDGE_URL:
        raise ProviderError("bridge")
    try:
        token = secret("bridge_token")
    except (OSError, RuntimeError):
        raise ProviderError("bridge") from None
    return SubscriptionAdapter(provider.kind, settings.BRIDGE_URL, token)


# Refused here, so they say nothing about the connection.
NOT_SENT = frozenset({"busy", "spend_cap", "unpriced"})
_slots = {}
_slots_lock = Lock()


def _slot(provider, drawing=False):
    """Limit simultaneous calls. Local models and subscriptions take one at a time.

    A drawing takes minutes, so it has its own places and never holds up the work.
    """
    single = providers.on_device(provider) or provider.is_subscription
    places = 2 if drawing else 1 if single else 3
    with _slots_lock:
        return _slots.setdefault(
            (provider.pk, single, drawing), BoundedSemaphore(places)
        )


def _timeout(provider, background=False):
    if provider.is_subscription:
        return 110  # Starts a program for every message. The bridge allows 120.
    if background:
        return 180  # Nobody is waiting on a page, and the text can be long.
    return 90 if providers.on_device(provider) else 60


def _send(entry, purpose, request, **limits):
    """Make one attempt within the spending limit and record what it used."""
    provider = entry.provider
    adapter = adapter_for(provider)
    drawing = isinstance(request, DrawRequest)
    slot = _slot(provider, drawing)
    if not slot.acquire(blocking=False):
        raise ProviderError("busy")
    try:
        call = usage.reserve(entry, purpose, request, **limits)
        started = monotonic()
        try:
            reply = adapter.draw(request) if drawing else adapter.generate(request)
        except ProviderError as exc:
            usage.settle(call, started, exc.reply, exc)
            raise
        except Exception:
            # The request may have been sent, so its reservation must stay.
            lost = ProviderError("incomplete", lost=True)
            usage.settle(call, started, None, lost)
            raise
        usage.settle(call, started, reply)
        return replace(reply, call_id=call.pk)
    finally:
        slot.release()


def generate(entry, purpose, system, messages, *, background=False, **limits):
    """One attempt with one model. The caller decides about a fallback."""
    return _send(
        entry,
        purpose,
        Request(
            system=system,
            messages=messages,
            model=entry.identifier,
            max_output_tokens=entry.max_output,
            timeout=_timeout(entry.provider, background),
        ),
        **limits,
    )


def speak(entry, text, speed=0, purpose="speak"):
    """Read one short phrase with one voice of a provider."""
    return _send(entry, purpose, SpeechRequest(text, entry.identifier, speed))


def read_aloud(entry, text, speed=0):
    """Read a whole reply. Returns once the sound starts, and yields it as it comes."""
    sound = _reading(entry, SpeechRequest(text, entry.identifier, speed))
    first = next(sound)  # Raises here if there will be no sound.

    def rest():
        yield first
        yield from sound

    return rest()


def _reading(entry, request):
    provider = entry.provider
    adapter = adapter_for(provider)
    slot = _slot(provider)
    if not slot.acquire(blocking=False):
        raise ProviderError("busy")
    try:
        call = usage.reserve(entry, "speak", request)
        started = monotonic()
        # Stopping half way is billed too, so it is recorded as read.
        reply, error = Audio(b"", request.characters), None
        try:
            yield from adapter.stream(request)
        except ProviderError as exc:
            reply, error = None, exc
            raise
        except Exception:
            reply, error = None, ProviderError("incomplete", lost=True)
            raise
        finally:
            usage.settle(call, started, reply, error)
    finally:
        slot.release()


def draw(entry, prompt, images):
    """Paint one picture. This takes a minute or two, so only the worker calls it."""
    return _send(entry, "look", DrawRequest(prompt, tuple(images), entry.identifier))


def list_models(provider):
    """Names offered by the provider, limited to what the form can store."""
    if providers.missing_key(provider):
        raise Conflict("أضف المفتاح أولًا.")
    names = adapter_for(provider).list_models()
    return [name for name in names if re.fullmatch(r"[!-~]{1,120}", name)][:500]


def check_connection(entry):
    """Send one short, possibly billed message. Return an error code or ''."""
    entry = ModelEntry.objects.select_related("provider").get(pk=entry.pk)
    provider = entry.provider
    if providers.missing_key(provider):
        raise Conflict("أضف المفتاح قبل الاختبار.")
    try:
        if provider.is_speech and not provider.reads_whole:
            speak(entry, "1 2 3", purpose="test")
        elif provider.reads_whole or providers.only_draws(entry):
            # A picture would be billed, and a free voice has only a few requests
            # a day. The list proves the key and the name.
            if entry.identifier not in adapter_for(provider).list_models():
                raise ProviderError("invalid_request")
        else:
            _send(
                entry,
                "test",
                Request(
                    system="Reply with one word.",
                    messages=[{"role": "user", "content": "Say OK."}],
                    model=entry.identifier,
                    max_output_tokens=min(entry.max_output, 1024),
                    timeout=60 if provider.is_subscription else 30,
                ),
            )
        error = ""
    except ProviderError as exc:
        if exc.code in NOT_SENT:
            return exc.code
        # A cut-off answer still proves the key, the address and the model.
        error = "" if exc.code == "incomplete" and exc.reply else exc.code
    # Discard the result if the owner changed the key or address meanwhile.
    Provider.objects.filter(
        pk=provider.pk, sealed_key=provider.sealed_key, base_url=provider.base_url
    ).update(tested_at=timezone.now(), test_ok=not error, test_error=error)
    return error
