"""Transactional application boundaries. No HTTP requests, paid APIs or external writes."""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import agent, identity
from .models import Brief, Draft, Event, Fact, Project, Runtime

log = logging.getLogger(__name__)


class Conflict(Exception):
    """The submitted action no longer describes the current data."""


@transaction.atomic
def create_project(name, actor):
    project, created = Project.objects.get_or_create(name=name)
    if created:
        Event.objects.create(kind=Event.Kind.CREATED, actor=actor, project=project)
    return project, created


@transaction.atomic
def submit(project, reference, service, body, actor):
    brief, created = Brief.objects.get_or_create(
        project=project,
        reference=reference,
        defaults={"service": service, "body": body},
    )
    if created:
        Event.objects.create(
            kind=Event.Kind.RECEIVED, brief=brief, project=project, actor=actor
        )
    elif brief.body != body or brief.service != service:
        raise Conflict(
            "هذا المرجع مرتبط بطلب مختلف في المشروع نفسه. راجع الطلب الأصلي."
        )
    return brief, created


@transaction.atomic
def update_memory(project_id, actor, *, fact_id=None, body=None, source=None):
    project = Project.objects.select_for_update().get(pk=project_id)
    if fact_id is not None:
        fact = project.facts.filter(pk=fact_id, active=True).first()
        if not fact:
            raise Conflict("هذه المعلومة لم تعد متاحة في المشروع.")
        fact.active = False
        fact.save(update_fields=["active"])
        kind = Event.Kind.RETIRED
    else:
        if project.facts.filter(body=body, active=True).exists():
            raise Conflict("سُجّلت هذه المعلومة بالفعل.")
        fact = Fact.objects.create(project=project, body=body, source=source)
        kind = Event.Kind.LEARNED
    project.memory_version += 1
    project.save(update_fields=["memory_version"])
    Event.objects.create(kind=kind, project=project, fact=fact, actor=actor)


@transaction.atomic
def set_paused(paused, actor):
    gate = Runtime.objects.select_for_update().get(pk=1)
    if gate.paused == paused:
        return
    gate.paused = paused
    gate.save(update_fields=["paused"])
    Event.objects.create(
        kind=Event.Kind.PAUSED if paused else Event.Kind.RESUMED, actor=actor
    )


def record_draft(brief, project, body, facts, *, actor=None):
    draft = Draft.objects.create(
        brief=brief,
        memory_version=project.memory_version,
        identity_version=identity.VERSION,
        disclosure=identity.DISCLOSURE,
        body=body,
    )
    draft.evidence.set(facts)
    brief.state = Brief.State.REVIEW
    brief.save(update_fields=["state"])
    Event.objects.create(
        kind=Event.Kind.EDITED if actor else Event.Kind.DRAFTED,
        actor=actor,
        project=project,
        brief=brief,
        draft=draft,
    )


@transaction.atomic
def step():
    # The lock serializes the pause gate and this short, local-only step.
    gate = Runtime.objects.select_for_update().get(pk=1)
    now = timezone.now()
    if not gate.heartbeat or now - gate.heartbeat >= timedelta(seconds=10):
        gate.heartbeat = now
        gate.save(update_fields=["heartbeat"])
    if gate.paused:
        return False
    brief = (
        Brief.objects.select_for_update(skip_locked=True)
        .filter(state=Brief.State.QUEUED)
        .order_by("pk")
        .first()
    )
    if not brief:
        return False
    project = Project.objects.select_for_update().get(pk=brief.project_id)
    facts = list(project.facts.filter(active=True)[:5])
    try:
        body = agent.compose(brief, facts)
    except Exception as error:
        # Do not log potentially sensitive user input or continuously retry bad jobs.
        log.error("Draft generation failed for %s (%s)", brief.pk, type(error).__name__)
        brief.state = Brief.State.FAILED
        brief.save(update_fields=["state"])
        Event.objects.create(kind=Event.Kind.FAILED, project=project, brief=brief)
    else:
        record_draft(brief, project, body, facts)
    return True


def is_stale(draft, project):
    return (
        draft.memory_version != project.memory_version
        or draft.identity_version != identity.VERSION
    )


@transaction.atomic
def review(brief_id, draft_id, action, actor, text=""):
    brief = Brief.objects.select_for_update().get(pk=brief_id)
    project = Project.objects.select_for_update().get(pk=brief.project_id)
    draft = brief.drafts.first()
    if brief.state not in (Brief.State.REVIEW, Brief.State.FAILED):
        raise Conflict("تغيّرت حالة الطلب. راجع أحدث نتيجة.")
    if draft_id != (draft.pk if draft else None):
        raise Conflict("هذه النسخة قديمة. افتح المسودة الحالية.")
    if action == "refresh":
        brief.state = Brief.State.QUEUED
        kind = Event.Kind.REFRESH
    elif brief.state != Brief.State.REVIEW or not draft:
        raise Conflict("لا توجد مسودة قابلة للمراجعة.")
    elif action == "reject":
        brief.state = Brief.State.REJECTED
        kind = Event.Kind.REJECTED
    elif is_stale(draft, project):
        raise Conflict("تغيّرت الذاكرة أو الهوية. أعد إعداد المسودة قبل اعتمادها.")
    elif action == "edit":
        if not text.strip() or len(text) > 6000:
            raise Conflict("أدخل نصًا صالحًا حتى 6000 حرف.")
        record_draft(brief, project, text.strip(), draft.evidence.all(), actor=actor)
        return
    elif action == "accept":
        brief.state = Brief.State.ACCEPTED
        kind = Event.Kind.ACCEPTED
    else:
        raise Conflict("إجراء غير معروف.")
    brief.save(update_fields=["state"])
    Event.objects.create(
        kind=kind, project=project, brief=brief, draft=draft, actor=actor
    )
