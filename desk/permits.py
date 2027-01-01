"""What he may send without asking again.

The owner gives this for one button of one kind of page, with a daily limit. The code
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
    """Where a form is sent, the same for every job or message."""
    return re.sub(r"\d+", "#", urlsplit(str(form["sends"][0])).path)[:300]


def used(permit):
    start = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    sent = Move.objects.filter(permit=permit, created_at__gte=start)
    return sent.exclude(state__in=["refused", "failed"]).count()


def match(form):
    """The permit that covers this form and still has room today."""
    if not form.get("sends"):
        return None
    permit = Permit.objects.filter(
        button=form["button"], path=place(form), active=True
    ).first()
    return permit if permit and used(permit) < permit.per_day else None


@transaction.atomic
def give(form, actor):
    if not form.get("sends") or not form["button"]:
        raise Conflict("الزر ده مش واضح، فلازم أسألك كل مرة.")
    permit, created = Permit.objects.get_or_create(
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
    rows = list(Permit.objects.filter(active=True))
    for row in rows:
        row.today = used(row)
    return rows
