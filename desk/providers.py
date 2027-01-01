"""Provider configuration, its audit trail and the development/production rule."""

import ipaddress
import re
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import IntegrityError, transaction
from django.utils import timezone

from . import vault
from .errors import Conflict
from .models import Event, ModelEntry, Provider, Route

AZURE_HOST = ".tts.speech.microsoft.com"
LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


def in_production():
    return settings.ENVIRONMENT != "development"


def is_public_address(value):
    address = ipaddress.ip_address(value)
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_global and not address.is_multicast


def is_local(base_url):
    """Judge the written address only. DNS answers must be checked on connection."""
    host = (urlsplit(base_url).hostname or "").lower()
    try:
        return not is_public_address(host)
    except ValueError:
        return "." not in host or host.endswith(LOCAL_SUFFIXES)


def clean_url(value):
    value = value.strip().rstrip("/")
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        valid = (
            parts.scheme in ("http", "https")
            and not re.search(r"[\s\\?#]", value)
            and parts.username is None
            and parts.port != 0
        )
    except ValueError:
        valid, host = False, ""
    if ":" not in host:
        labels = host.split(".")
        valid = valid and all(
            re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?", label)
            for label in labels
        )
        # Resolvers read forms such as 127.1 or 0x7f000001 as IP addresses.
        if valid and re.fullmatch(r"\d+|0[xX][0-9A-Fa-f]*", labels[-1]):
            try:
                ipaddress.ip_address(host)
            except ValueError:
                valid = False
    if not valid:
        raise Conflict("عنوان البروفايدر غير صالح.")
    if parts.scheme == "http" and not is_local(value):
        raise Conflict("العناوين الخارجية تتطلب HTTPS.")
    return value


def clean_address(kind, value):
    """An Azure resource is known by its region, so its host is never typed."""
    if kind == Provider.Kind.AZURE_SPEECH:
        region = value.strip().lower()
        if not re.fullmatch(r"[a-z][a-z0-9]{3,29}", region):
            raise Conflict("اكتب المنطقة كما تظهر في Azure، مثل westeurope.")
        return f"https://{region}{AZURE_HOST}"
    return clean_url(value)


def region(provider):
    return (urlsplit(provider.base_url).hostname or "").split(".")[0]


def clean_key(value):
    value = value.strip()
    if not re.fullmatch(r"[!-~]{8,512}", value):
        raise Conflict("صيغة المفتاح غير صالحة.")
    return value


def blocked_reason(provider):
    if not in_production():
        return ""
    if provider.is_subscription:
        return "الاشتراكات متاحة في التطوير فقط. استخدم مفتاح API."
    if provider.base_url and (
        is_local(provider.base_url) or not provider.base_url.startswith("https://")
    ):
        return "العناوين المحلية متاحة في التطوير فقط."
    return ""


def enforce_environment():
    """Refuse to start production while a development-only provider is enabled."""
    if not in_production():
        return
    blocked = [
        p.name for p in Provider.objects.filter(enabled=True) if blocked_reason(p)
    ]
    if blocked:
        raise ImproperlyConfigured(
            "Development-only providers are enabled in production: "
            + ", ".join(blocked)
            + ". After moving data to a server, run: python manage.py moved"
        )


def _log(kind, provider, actor):
    Event.objects.create(kind=kind, provider=provider, actor=actor)


def save_checked(entry):
    try:
        with transaction.atomic():
            entry.save()
    except IntegrityError:
        raise Conflict("الاسم مستخدم بالفعل أو القيم غير صالحة.") from None


def _seal(provider, key):
    if provider.is_subscription:
        raise Conflict("بروفايدر الاشتراك لا يحتاج إلى مفتاح.")
    key = clean_key(key)
    provider.sealed_key = vault.seal(key, provider.kind, provider.base_url)
    provider.key_hint = key[-4:]
    _untested(provider)


def _untested(provider):
    provider.tested_at = provider.test_ok = None
    provider.test_error = ""


def missing_key(provider):
    keyless = provider.is_subscription or on_device(provider)
    return not keyless and not provider.sealed_key


def on_device(provider):
    return bool(provider.base_url) and is_local(provider.base_url)


def usable(entry):
    provider = entry.provider
    return (
        entry.enabled
        and provider.enabled
        and not blocked_reason(provider)
        and not missing_key(provider)
    )


def only_draws(entry):
    """OpenAI's image models cannot answer a message."""
    return entry.identifier.startswith("gpt-image")


def can_draw(entry):
    """Whether it can paint the owner's appearance from a photo."""
    provider = entry.provider
    if provider.kind == Provider.Kind.CODEX_CLI:
        return True
    return only_draws(entry) and provider.kind == Provider.Kind.OPENAI_COMPATIBLE


def usable_models():
    """Models that write text. voices.py offers the ones that speak."""
    rows = ModelEntry.objects.select_related("provider").order_by(
        "provider__name", "identifier"
    )
    return [
        e for e in rows if usable(e) and not e.provider.is_speech and not only_draws(e)
    ]


def sleeping_painter():
    """A model that could paint if the owner turned it on."""
    rows = ModelEntry.objects.select_related("provider").order_by("pk")
    return next(
        (e for e in rows if can_draw(e) and not blocked_reason(e.provider)), None
    )


def drawing_models():
    rows = ModelEntry.objects.select_related("provider").order_by(
        "provider__name", "pk"
    )
    return [entry for entry in rows if can_draw(entry) and usable(entry)]


def routes():
    """The owner's choices by purpose. A missing purpose has no choice yet."""
    rows = Route.objects.select_related("primary__provider", "fallback__provider")
    return {row.purpose: row for row in rows}


@transaction.atomic
def create(actor, name, kind, *, base_url="", key="", **options):
    """New providers start disabled."""
    if kind in Provider.WITH_ADDRESS:
        base_url = clean_address(kind, base_url)
    elif base_url:
        raise Conflict("هذا النوع لا يقبل عنوانًا مخصصًا.")
    provider = Provider(name=name, kind=kind, base_url=base_url, **options)
    if key:
        _seal(provider, key)
    save_checked(provider)
    _log(Event.Kind.PROVIDER_ADDED, provider, actor)
    return provider


@transaction.atomic
def update(
    provider_id,
    actor,
    *,
    name=None,
    base_url=None,
    share_notes=None,
    monthly_limit=None,
):
    provider = Provider.objects.select_for_update().get(pk=provider_id)
    if base_url is not None:
        if provider.kind not in Provider.WITH_ADDRESS:
            raise Conflict("هذا النوع لا يقبل عنوانًا مخصصًا.")
        base_url = clean_address(provider.kind, base_url)
        if base_url != provider.base_url:
            # The owner gave this key to the old host and must enter it again.
            provider.base_url = base_url
            provider.sealed_key = provider.key_hint = ""
            provider.enabled = False
            _untested(provider)
    for field, value in (
        ("name", name),
        ("share_notes", share_notes),
        ("monthly_limit", monthly_limit),
    ):
        if value is not None:
            setattr(provider, field, value)
    save_checked(provider)
    _log(Event.Kind.PROVIDER_CHANGED, provider, actor)
    return provider


@transaction.atomic
def set_key(provider_id, actor, key):
    """Replace the key. An empty value removes it and disables the provider."""
    provider = Provider.objects.select_for_update().get(pk=provider_id)
    if key:
        _seal(provider, key)
    else:
        provider.sealed_key = provider.key_hint = ""
        provider.enabled = provider.enabled and not missing_key(provider)
        _untested(provider)
    provider.save()
    _log(Event.Kind.PROVIDER_KEY, provider, actor)
    return provider


@transaction.atomic
def set_enabled(provider_id, actor, enabled):
    provider = Provider.objects.select_for_update().get(pk=provider_id)
    if enabled:
        if reason := blocked_reason(provider):
            raise Conflict(reason)
        if missing_key(provider):
            raise Conflict("أضف المفتاح قبل التفعيل.")
    if provider.enabled != enabled:
        provider.enabled = enabled
        provider.save(update_fields=["enabled"])
        kind = Event.Kind.PROVIDER_ON if enabled else Event.Kind.PROVIDER_OFF
        _log(kind, provider, actor)
    return provider


def reveal_key(provider):
    """Decrypt for an outgoing call only. Never render or log the result."""
    if not provider.sealed_key:
        return ""
    return vault.unseal(provider.sealed_key, provider.kind, provider.base_url)


@transaction.atomic
def save_model(provider_id, actor, identifier, **values):
    """Create or change one model. Prices are micro-USD per million tokens."""
    provider = Provider.objects.select_for_update().get(pk=provider_id)
    entry = provider.models.filter(identifier=identifier).first() or ModelEntry(
        provider=provider, identifier=identifier
    )
    old = (entry.input_price, entry.output_price)
    for field, value in values.items():
        setattr(entry, field, value)
    if (entry.input_price, entry.output_price) != old:
        entry.priced_at = timezone.now()
    save_checked(entry)
    _log(Event.Kind.MODEL_CHANGED, provider, actor)
    return entry


@transaction.atomic
def set_route(actor, purpose, primary, fallback=None):
    for entry in filter(None, (primary, fallback)):
        # The caller's copy may be stale.
        entry.refresh_from_db()
        if not entry.enabled or not entry.provider.enabled:
            raise Conflict("فعّل البروفايدر والموديل قبل اختيارهما.")
    if fallback == primary:
        raise Conflict("اختر موديلًا بديلًا مختلفًا.")
    route, _ = Route.objects.update_or_create(
        purpose=purpose, defaults={"primary": primary, "fallback": fallback}
    )
    _log(Event.Kind.ROUTE_CHANGED, primary.provider, actor)
    return route
