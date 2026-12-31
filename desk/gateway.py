"""Connect a stored provider to its adapter. Never hold a transaction here."""

import re
from threading import BoundedSemaphore, Lock
from time import monotonic

from django.conf import settings
from django.utils import timezone

from nasaq.secrets import secret

from . import providers
from .adapters import (
    AnthropicAdapter,
    OpenAICompatibleAdapter,
    ProviderError,
    Request,
    SubscriptionAdapter,
)
from .errors import Conflict
from .models import Call, Provider


def adapter_for(provider):
    if reason := providers.blocked_reason(provider):
        raise Conflict(reason)
    if provider.kind == Provider.Kind.ANTHROPIC:
        return AnthropicAdapter(providers.reveal_key(provider))
    if provider.kind == Provider.Kind.OPENAI_COMPATIBLE:
        return OpenAICompatibleAdapter(
            providers.reveal_key(provider), provider.base_url
        )
    # blocked_reason has already refused subscriptions in production.
    if not settings.BRIDGE_URL:
        raise ProviderError("bridge")
    try:
        token = secret("bridge_token")
    except (OSError, RuntimeError):
        raise ProviderError("bridge") from None
    return SubscriptionAdapter(provider.kind, settings.BRIDGE_URL, token)


_slots = {}
_slots_lock = Lock()


def _slot(provider):
    """Limit simultaneous calls. Local models and subscriptions take one at a time."""
    single = providers.on_device(provider) or provider.is_subscription
    with _slots_lock:
        return _slots.setdefault(
            (provider.pk, single), BoundedSemaphore(1 if single else 3)
        )


def _timeout(provider):
    if provider.is_subscription:
        return 110  # Starts a program for every message. The bridge allows 120.
    return 90 if providers.on_device(provider) else 60


def _record(entry, purpose, started, reply, error=None):
    """Keep usage and cost only. Prompts and replies are never stored here."""
    cost = tokens_in = tokens_out = None
    if reply:
        tokens_in, tokens_out = reply.input_tokens, reply.output_tokens
        billable = not entry.provider.is_subscription
        if billable and None not in (
            tokens_in,
            tokens_out,
            entry.input_price,
            entry.output_price,
        ):
            total = tokens_in * entry.input_price + tokens_out * entry.output_price
            cost = -(-total // 1_000_000)
    state = Call.State.DONE
    if error:
        state = Call.State.LOST if error.lost else Call.State.FAILED
    Call.objects.create(
        model=entry,
        purpose=purpose,
        state=state,
        billing=Call.Billing.SUBSCRIPTION
        if entry.provider.is_subscription
        else Call.Billing.API,
        error=error.code if error else "",
        input_tokens=tokens_in,
        output_tokens=tokens_out,
        cost=cost,
        duration_ms=int((monotonic() - started) * 1000),
        provider_request_id=(reply.request_id if reply else "")[:120],
    )


def generate(entry, purpose, system, messages):
    """One attempt with one model. The caller decides about a fallback."""
    provider = entry.provider
    adapter = adapter_for(provider)
    slot = _slot(provider)
    if not slot.acquire(blocking=False):
        raise ProviderError("busy")
    started = monotonic()
    try:
        reply = adapter.generate(
            Request(
                system=system,
                messages=messages,
                model=entry.identifier,
                max_output_tokens=entry.max_output,
                timeout=_timeout(provider),
            )
        )
    except ProviderError as exc:
        _record(entry, purpose, started, exc.reply, exc)
        raise
    finally:
        slot.release()
    _record(entry, purpose, started, reply)
    return reply


def list_models(provider):
    """Names offered by the provider, limited to what the form can store."""
    if providers.missing_key(provider):
        raise Conflict("أضف المفتاح أولًا.")
    names = adapter_for(provider).list_models()
    return [name for name in names if re.fullmatch(r"[!-~]{1,120}", name)][:500]


def check_connection(entry):
    """Send one short, possibly billed message. Return an error code or ''."""
    provider = Provider.objects.get(pk=entry.provider_id)
    if providers.missing_key(provider):
        raise Conflict("أضف المفتاح قبل الاختبار.")
    try:
        adapter = adapter_for(provider)
        adapter.generate(
            Request(
                system="Reply with one word.",
                messages=[{"role": "user", "content": "Say OK."}],
                model=entry.identifier,
                max_output_tokens=min(entry.max_output, 1024),
                timeout=60 if provider.is_subscription else 30,
            )
        )
        error = ""
    except ProviderError as exc:
        # A cut-off answer still proves the key, the address and the model.
        error = "" if exc.code == "incomplete" and exc.reply else exc.code
    # Discard the result if the owner changed the key or address meanwhile.
    Provider.objects.filter(
        pk=provider.pk, sealed_key=provider.sealed_key, base_url=provider.base_url
    ).update(tested_at=timezone.now(), test_ok=not error, test_error=error)
    return error
