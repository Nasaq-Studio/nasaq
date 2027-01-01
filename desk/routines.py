"""Goals that start by themselves at set times."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import missions
from .errors import Conflict
from .models import Event, Mission, Routine, Runtime

MOST = 10


def after(moment, every, now):
    """The next time after now. Days keep their hour when the clocks change."""
    zone = timezone.get_current_timezone()
    while moment <= now:
        if every < 24:
            moment += timedelta(hours=every)
        else:
            wall = timezone.localtime(moment).replace(tzinfo=None)
            moment = (wall + timedelta(hours=every)).replace(tzinfo=zone)
    return moment


@transaction.atomic
def add(goal, every, at, actor, site=None):
    """`at` is the time of day of the first start, today or tomorrow."""
    Runtime.objects.select_for_update().get(pk=1)
    goal = goal.strip()
    if not 1 <= len(goal) <= 1000:
        raise Conflict("اكتب المطلوب، حتى 1000 حرف.")
    if Routine.objects.filter(active=True).count() >= MOST:
        raise Conflict(f"أقصى عدد للمواعيد {MOST}. الغي واحد الأول.")
    site = missions.place(site)
    now = timezone.localtime()
    first = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    if first <= now:
        first = after(first, min(every, 24), now)
    row = Routine.objects.create(site=site, goal=goal, every=every, next_at=first)
    Event.objects.create(kind=Event.Kind.ROUTINE_ADDED, actor=actor)
    return row


@transaction.atomic
def remove(pk, actor):
    Runtime.objects.select_for_update().get(pk=1)  # Not while the worker starts it.
    if Routine.objects.filter(pk=pk, active=True).update(active=False):
        Event.objects.create(kind=Event.Kind.ROUTINE_REMOVED, actor=actor)


@transaction.atomic
def advance():
    """Start what is due. A time that passed while the program was off starts once."""
    if Runtime.objects.select_for_update().get(pk=1).paused:
        return False
    now = timezone.now()
    row = Routine.objects.filter(active=True, next_at__lte=now).first()
    if not row:
        return False
    row.next_at = after(row.next_at, row.every, now)
    row.save(update_fields=["next_at"])
    if not row.missions.filter(state__in=[*Mission.OPEN, "queued"]).exists():
        try:
            missions.start(row.goal, None, site=row.site, routine=row)
        except Conflict:
            pass  # The browser is off or the queue is full. It tries again next time.
    return True
