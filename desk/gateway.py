"""Connect a stored provider to its adapter. Never hold a transaction here."""

import re

from django.utils import timezone

from . import providers
from .adapters import (
    AnthropicAdapter,
    OpenAICompatibleAdapter,
    ProviderError,
    Request,
)
from .models import Provider
from .services import Conflict


def adapter_for(provider):
    if reason := providers.blocked_reason(provider):
        raise Conflict(reason)
    if provider.kind == Provider.Kind.ANTHROPIC:
        return AnthropicAdapter(providers.reveal_key(provider))
    if provider.kind == Provider.Kind.OPENAI_COMPATIBLE:
        return OpenAICompatibleAdapter(
            providers.reveal_key(provider), provider.base_url
        )
    raise Conflict("هذا النوع غير متاح بعد.")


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
    adapter = adapter_for(provider)
    try:
        adapter.generate(
            Request(
                system="Reply with one word.",
                messages=[{"role": "user", "content": "Say OK."}],
                model=entry.identifier,
                max_output_tokens=min(entry.max_output, 1024),
                timeout=30,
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
