"""What he may send without asking again.

The owner gives this for one button of one kind of page on one site, with a daily limit. The code
compares them, so neither a page nor a model can widen it.
"""

import re
from decimal import Decimal
from urllib.parse import urlsplit

from django.db import transaction
from django.utils import timezone

from .errors import Conflict
from .models import Event, Move, Permit

PER_DAY = 5
SHORT = 60  # A longer value is a text, not a price or a time.
PLAIN = r"\d{1,12}(\.\d{1,6})?"
NUMBER = r"\d{1,9}(?:,\d{3})*(?:\.\d+)?"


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


def _amount(value):
    """(number, unit) of a value such as $220 or 3 days, or nothing.

    A date, a range or a negative number is not one amount.
    """
    found = re.fullmatch(rf"([^\d.,:/+\-]*)({NUMBER})([^\d.,:/+\-]*)", value)
    number = found and found[2].replace(",", "")
    if not found or not re.fullmatch(PLAIN, number):
        return None
    unit = " ".join(f"{found[1]} {found[3]}".lower().split())
    return Decimal(number), unit


def numbers(form):
    """The fields that hold a price, a time or a date: [(field, value)]."""
    rows = [(str(n)[:200], str(v).strip()) for n, v in form.get("fields") or []]
    return [(n, v) for n, v in rows if len(v) <= SHORT and re.search(r"\d", v)]


def fits(form, permit):
    """Whether every number is within what the owner allowed for its field."""
    for name, value in form.get("fields") or []:
        name, value = str(name)[:200], str(value).strip()
        limit, amount = permit.limits.get(name), _amount(value)
        if limit is None:
            if (name, value) in numbers(form):
                return False  # He never saw a number here.
        elif isinstance(limit, str):
            if value != limit:
                return False
        elif not amount or amount[1] != limit[2]:
            return False
        elif not Decimal(limit[0]) <= amount[0] <= Decimal(limit[1]):
            return False
    return True


def _merged(limits, form):
    """The limits after the owner allows this form too."""
    limits = dict(limits)
    for name, value in numbers(form):
        limit, amount = limits.get(name), _amount(value)
        if not amount:
            limits[name] = value
            continue
        number, unit = amount
        least = most = number
        if isinstance(limit, list) and limit[2] == unit:
            least, most = min(Decimal(limit[0]), least), max(Decimal(limit[1]), most)
        limits[name] = [str(least), str(most), unit]
    return limits


def preview(form, site):
    """What "do not ask again" would allow, for the owner to read first."""
    if not form.get("sends"):
        return []
    permit = Permit.objects.filter(
        site=site, button=form["button"][:200], path=place(form), active=True
    ).first()
    limits, rows = _merged(permit.limits if permit else {}, form), []
    for name, value in numbers(form):
        limit = limits[name]
        if isinstance(limit, list) and limit[0] != limit[1]:
            value = f"{limit[0]} - {limit[1]} {limit[2]}".strip()
        rows.append((name, value))
    return rows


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
    if not permit or used(permit) >= permit.per_day or not fits(form, permit):
        return None
    return permit


def holds(move):
    """Whether the permit of a move still stands at the moment of sending it."""
    permit = Permit.objects.select_for_update().get(pk=move.permit_id)
    return (
        permit.active
        and permit.site.enabled
        and used(permit, besides=move.pk) < permit.per_day
        and fits(move.detail["form"], permit)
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
    permit.limits = _merged(permit.limits, form)
    permit.save(update_fields=["limits"])
    if created:
        Event.objects.create(kind=Event.Kind.PERMIT_ADDED, actor=actor)
    return permit


@transaction.atomic
def limit(pk, number, ranges=()):
    """Change the daily limit, and the numbers of its fields: [(field, least, most)]."""
    permit = Permit.objects.select_for_update().filter(pk=pk, active=True).first()
    if not permit:
        return
    permit.per_day = number
    for name, least, most in ranges:
        if not isinstance(permit.limits.get(name), list):
            continue
        if not all(re.fullmatch(PLAIN, n) for n in (least, most)):
            raise Conflict("اكتب أرقام بس في الحدود.")
        if Decimal(least) > Decimal(most):
            raise Conflict("أقل رقم لازم يكون أصغر من أكبر رقم.")
        permit.limits[name] = [
            str(Decimal(least)),
            str(Decimal(most)),
            permit.limits[name][2],
        ]
    permit.save(update_fields=["per_day", "limits"])


@transaction.atomic
def remove(pk, actor):
    if Permit.objects.filter(pk=pk, active=True).update(active=False):
        Event.objects.create(kind=Event.Kind.PERMIT_REMOVED, actor=actor)


def listed():
    rows = list(Permit.objects.filter(active=True).select_related("site"))
    for row in rows:
        row.today = used(row)
        row.ranges = [(k, *v) for k, v in row.limits.items() if isinstance(v, list)]
        row.fixed = [(k, v) for k, v in row.limits.items() if isinstance(v, str)]
    return rows
