"""Transactional application boundaries. Model calls stay outside transactions."""

import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import agent, identity, inference, memory, team
from .errors import Conflict
from .models import Brief, Call, Draft, Event, Fact, Project, Run, Runtime, Step

log = logging.getLogger(__name__)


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
    """Add a note, retire one, or replace one with new text.

    Without a project the note belongs to every project, so all of them change.
    """
    projects = Project.objects.select_for_update().order_by("pk")
    if project_id is not None:
        projects = projects.filter(pk=project_id)
    projects = list(projects)
    pinned = False
    if fact_id is not None:
        fact = (
            Fact.objects.select_for_update()
            .filter(pk=fact_id, project=project_id, active=True)
            .first()
        )
        if not fact:
            raise Conflict("هذه الملاحظة لم تعد متاحة.")
        if (body, source) == (fact.body, fact.source):
            raise Conflict("لم يتغيّر شيء في الملاحظة.")
        fact.active = False
        fact.save(update_fields=["active"])
        pinned = fact.pinned
        _log_note(Event.Kind.RETIRED, fact, actor)
    if body is not None:
        known = Q(project=project_id) | Q(project=None)
        if Fact.objects.filter(known, body=body, active=True).exists():
            raise Conflict("هذه الملاحظة محفوظة بالفعل.")
        fact = Fact.objects.create(
            project_id=project_id, body=body, source=source, pinned=pinned
        )
        _log_note(Event.Kind.LEARNED, fact, actor)
    for project in projects:
        project.memory_version += 1
        if fact_id is not None:  # Earlier replies can repeat the retired text.
            project.context_version = project.memory_version
        project.save(update_fields=["memory_version", "context_version"])


def _log_note(kind, fact, actor):
    Event.objects.create(kind=kind, project=fact.project, fact=fact, actor=actor)


def pin(fact_id, pinned):
    """Choose what is sent first. The text is the same, so no draft becomes old."""
    if not Fact.objects.filter(pk=fact_id, active=True).update(pinned=pinned):
        raise Conflict("هذه الملاحظة لم تعد متاحة.")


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
    persona = identity.current()
    draft = Draft.objects.create(
        brief=brief,
        memory_version=project.memory_version,
        identity_version=persona.version,
        disclosure=persona.disclosure,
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


def _fail(brief, project, error):
    # Do not log potentially sensitive user input or continuously retry bad jobs.
    # An InferenceError holds only a safe code.
    reason = error if isinstance(error, inference.InferenceError) else ""
    log.error(
        "Draft generation failed for %s (%s %s)",
        brief.pk,
        type(error).__name__,
        reason,
    )
    brief.state = Brief.State.FAILED
    brief.save(update_fields=["state"])
    Event.objects.create(kind=Event.Kind.FAILED, project=project, brief=brief)


@transaction.atomic
def _next_brief():
    """Finish a template draft here, or return the inputs of a model draft."""
    # The lock serializes the pause gate and this short, local-only step.
    gate = Runtime.objects.select_for_update().get(pk=1)
    now = timezone.now()
    if not gate.heartbeat or now - gate.heartbeat >= timedelta(seconds=10):
        gate.heartbeat = now
        gate.save(update_fields=["heartbeat"])
    if gate.paused:
        return False, None
    brief = (
        Brief.objects.select_for_update(skip_locked=True)
        .filter(state=Brief.State.QUEUED)
        .exclude(runs__state=Run.State.ACTIVE)  # The team is working on it.
        .order_by("pk")
        .first()
    )
    if not brief:
        return False, None
    project = Project.objects.select_for_update().get(pk=brief.project_id)
    facts = list(memory.notes(project))
    turn = brief.turn_set.first()
    if turn:
        return True, (brief, project, facts, turn)
    facts = memory.rank(facts, brief.body)[:5]  # The template lists them in full.
    try:
        body = agent.compose(brief, facts)
    except Exception as error:
        _fail(brief, project, error)
    else:
        record_draft(brief, project, body, facts)
    return True, None


@transaction.atomic
def _save_model_draft(brief, project, answer, error):
    gate = Runtime.objects.select_for_update().get(pk=1)
    gate.heartbeat = timezone.now()
    gate.save(update_fields=["heartbeat"])
    current = Brief.objects.select_for_update().get(pk=brief.pk)
    if gate.paused or current.state != Brief.State.QUEUED:
        return False
    latest = Project.objects.select_for_update().get(pk=project.pk)
    if latest.memory_version != project.memory_version:
        return True  # Still queued. The next step uses the current notes.
    if error:
        _fail(current, latest, error)
    else:
        record_draft(current, latest, answer.text, answer.facts)
    return True


def step():
    worked, job = _next_brief()
    if not job:
        return worked
    # A studio draft was written by a model, so rewrite it with the owner's current
    # draft model. Never hold a transaction or lock across network I/O.
    brief, project, facts, turn = job
    answer = error = None
    try:
        answer = inference.generate(
            project, turn.prompt, turn.language, True, facts, before=turn.pk
        )
    except inference.InferenceError as exc:
        error = exc
    return _save_model_draft(brief, project, answer, error)


def worker_online():
    """One call of the worker can take longer than the time between heartbeats."""
    now = timezone.now()
    beat = Runtime.objects.get(pk=1).heartbeat
    if beat and beat > now - timedelta(seconds=45):
        return True
    recent = now - timedelta(minutes=5)
    return (
        Step.objects.filter(state=Step.State.RUNNING, started_at__gt=recent).exists()
        or Call.objects.filter(
            purpose__in=["suggest", "browse", "review"],
            state=Call.State.RESERVED,
            created_at__gt=recent,
        ).exists()
    )


def is_stale(draft, project):
    """A new name changes the disclosure. A new style does not invalidate a draft."""
    return (
        draft.memory_version != project.memory_version
        or draft.disclosure != identity.current().disclosure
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
        lead = team.orchestrator()
        if lead.enabled and brief.runs.exists():
            team.new_run(brief, project, lead)  # Plan again with the current notes.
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
        if not text.strip() or len(text) > 12_000:
            raise Conflict("أدخل نصًا صالحًا حتى 12000 حرف.")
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
