"""Usage and the monthly spending limit. Money is in integer micro-USD.

The highest possible cost is reserved before a call and replaced by the real cost
after it. If the answer is lost the reservation stays, because the provider may have
billed the work. Prompts and replies are never stored here.
"""

from datetime import datetime
from time import monotonic

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from . import providers
from .adapters import DrawRequest, ProviderError, SpeechRequest
from .models import Call, Provider

MILLION = 1_000_000
CHARGED = Coalesce("cost", "reserved_cost")


def month(year=None, number=None):
    """Start of a calendar month in the owner's time zone, and of the next one."""
    if year is None:
        today = timezone.localtime()
        year, number = today.year, today.month
    zone = timezone.get_current_timezone()
    start = datetime(year, number, 1, tzinfo=zone)
    return start, datetime(year + number // 12, number % 12 + 1, 1, tzinfo=zone)


def in_month(start, end):
    return Call.objects.filter(created_at__gte=start, created_at__lt=end)


def committed(provider):
    """This month's known costs and open reservations."""
    calls = in_month(*month()).filter(model__provider=provider)
    return calls.aggregate(total=Sum(CHARGED))["total"] or 0


def run_cost(run):
    """Known costs and open reservations of one team request."""
    calls = Call.objects.filter(step__run=run)
    return calls.aggregate(total=Sum(CHARGED))["total"] or 0


def mission_cost(mission):
    """Known costs and open reservations of one browser mission."""
    return mission.calls.aggregate(total=Sum(CHARGED))["total"] or 0


def priced(entry):
    return None not in (entry.input_price, entry.output_price)


def price(entry, tokens_in, tokens_out):
    total = tokens_in * entry.input_price + tokens_out * entry.output_price
    return -(-total // MILLION)  # Round up to a whole micro-USD.


def billing(entry):
    if entry.provider.is_subscription:
        return Call.Billing.SUBSCRIPTION
    if providers.on_device(entry.provider) and not priced(entry):
        return Call.Billing.LOCAL
    return Call.Billing.API


def highest_cost(entry, request):
    if isinstance(request, SpeechRequest):
        return price(entry, request.characters, 0)  # Known before it is sent.
    if isinstance(request, DrawRequest):
        # A large picture takes up to some 6,000 tokens in either direction.
        return price(entry, len(request.prompt) + 8_000 * len(request.images), 10_000)
    # A token holds at least one byte. Add room for the format around each message.
    texts = [request.system, *(turn["content"] for turn in request.messages)]
    tokens_in = sum(len(text.encode()) + 20 for text in texts) + 100
    return price(entry, tokens_in, request.max_output_tokens)


@transaction.atomic(durable=True)  # Must be committed before the call is sent.
def reserve(entry, purpose, request, step=None, budget=None, mission=None):
    """Record the call before it is sent, or refuse it. `budget` limits one request."""
    kind = billing(entry)
    cost = 0
    if kind == Call.Billing.API:
        if priced(entry):
            # The lock makes simultaneous calls count each other.
            provider = Provider.objects.select_for_update().get(pk=entry.provider_id)
            cost = highest_cost(entry, request)
            if budget is not None and cost > max(budget, 0):
                raise ProviderError("run_cap")
            if cost and committed(provider) + cost > provider.monthly_limit:
                raise ProviderError("spend_cap")
        elif providers.in_production():
            raise ProviderError("unpriced")
    return Call.objects.create(
        model=entry,
        purpose=purpose,
        billing=kind,
        reserved_cost=cost,
        step=step,
        mission=mission,
    )


def settle(call, started, reply, error=None):
    call.state = Call.State.DONE
    if error:
        call.state = Call.State.LOST if error.lost else Call.State.FAILED
        call.error = error.code
    if reply:
        call.input_tokens, call.output_tokens = reply.input_tokens, reply.output_tokens
        call.provider_request_id = reply.request_id[:120]
    if call.billing == Call.Billing.API and priced(call.model):
        if call.input_tokens is not None and call.output_tokens is not None:
            call.cost = price(call.model, call.input_tokens, call.output_tokens)
        elif call.state == Call.State.FAILED and not reply:
            call.cost = 0  # The provider rejected the request without an answer.
    call.duration_ms = int((monotonic() - started) * 1000)
    call.save()


def summary(start, end):
    """One entry per provider with its models, for the usage page."""
    calls = in_month(start, end)
    api = Q(billing=Call.Billing.API)
    rows = (
        calls.order_by()
        .values("model_id", "billing")
        .annotate(
            calls=Count("pk"),
            failed=Count("pk", filter=Q(state__in=["failed", "lost"])),
            tokens_in=Coalesce(Sum("input_tokens"), 0),
            tokens_out=Coalesce(Sum("output_tokens"), 0),
            charged=Coalesce(Sum(CHARGED, filter=api), 0),
            held=Coalesce(Sum("reserved_cost", filter=api & Q(cost=None)), 0),
            unpriced=Count("pk", filter=api & Q(cost=None, reserved_cost=0)),
        )
        .order_by("-charged", "-calls")
    )
    result = {
        row.pk: {"provider": row, "rows": [], "charged": 0, "held": 0, "unpriced": 0}
        for row in Provider.objects.prefetch_related("models")
    }
    entries = {
        entry.pk: entry
        for item in result.values()
        for entry in item["provider"].models.all()
    }
    for row in rows:
        entry = entries[row["model_id"]]
        item = result[entry.provider_id]
        item["rows"].append(
            row | {"model": entry, "billing": Call.Billing(row["billing"])}
        )
        for name in ("charged", "held", "unpriced"):
            item[name] += row[name]
    for item in result.values():
        limit = item["provider"].monthly_limit
        item["percent"] = min(100, item["charged"] * 100 // limit) if limit else 100
        item["reached"] = item["charged"] >= limit
        item["metered"] = any(r["billing"] == Call.Billing.API for r in item["rows"])
    return [item for item in result.values() if item["rows"]]


def recent(start, end):
    return in_month(start, end).select_related("model__provider")
