"""What he may send without asking again.

The owner gives this for one button of one kind of page on one site, with a daily limit. The code
compares them, so neither a page nor a model can widen it.
"""

import re
from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone

from .errors import Conflict
from .models import Event, Move, Permit

PER_DAY = 5


def place(form):
    """Where a form is sent and what its button adds, the same for every job or message.

    Empty when it is too long to compare, or a script does not say what it does.
    """
    address, name, value = (*map(str, form["sends"]), "", "")[:3]
    if name == "script" and not value:
        return ""
    parts = urlsplit(address)
    text = parts.path + (f"?{parts.query}" if parts.query else "")
    text += f" {name}={value}" if name else ""
    text = re.sub(r"\d+", "#", text)
    return text if len(text) <= 300 else ""


def used(permit, besides=None):
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    sent = Move.objects.filter(permit=permit, created_at__gte=start)
    sent = sent.exclude(state__in=["refused", "failed"])
    return sent.exclude(pk=besides).count()


def match(form, site):
    """The permit that covers this form and still has room today."""
    if not form.get("sends") or not place(form):
        return None
    permit = Permit.objects.filter(
        site=site, button=form["button"], path=place(form), active=True
    ).first()
    return permit if permit and used(permit) < permit.per_day else None


def holds(move):
    """Whether the permit of a move still stands at the moment of sending it."""
    permit = Permit.objects.select_for_update().get(pk=move.permit_id)
    return (
        permit.active
        and permit.site.enabled
        and used(permit, besides=move.pk) < permit.per_day
    )


@transaction.atomic
def give(form, site, actor):
    if not form.get("sends") or not form["button"] or not place(form):
        raise Conflict("الزر ده مش واضح، فلازم أسألك كل مرة.")
    permit, created = Permit.objects.get_or_create(
        site=site,
        button=form["button"][:200],
        path=place(form),
        active=True,
        defaults={"per_day": PER_DAY},
    )
    if created:
        Event.objects.create(kind=Event.Kind.PERMIT_ADDED, actor=actor)
    return permit


def limit(pk, number):
    Permit.objects.filter(pk=pk, active=True).update(per_day=number)


@transaction.atomic
def remove(pk, actor):
    if Permit.objects.filter(pk=pk, active=True).update(active=False):
        Event.objects.create(kind=Event.Kind.PERMIT_REMOVED, actor=actor)


def listed():
    rows = list(Permit.objects.filter(active=True).select_related("site"))
    for row in rows:
        row.today = used(row)
    return rows
