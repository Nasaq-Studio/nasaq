"""Convert explicit owner requests to local actions; model output is always plain text."""

import re
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from . import inference, services
from .models import Brief, Project, Runtime, Turn

REMEMBER = re.compile(r"^(?:remember(?: that)?|تذكر|افتكر)[\s:،,]+(.+)", re.I | re.S)
DRAFT = re.compile(
    r"^(?:draft|prepare a draft|write a draft|اكتب مسودة|جهز مسودة)[\s:،,]+(.+)",
    re.I | re.S,
)
STATUS = re.compile(
    r"^(?:(?:hey )?(?:nasaq|نسق)[,،]? )?(?:status|work status|what(?:'s| is) (?:your status|going on)|what (?:are you|have you been) "
    r"(?:working on|doing)|what did you do|ماذا تفعل|بتعمل ايه|حالة العمل)(?: (?:now|today|right now|الآن|دلوقتي))?[.!?؟]*$",
    re.I,
)


def activity(project):
    runtime = Runtime.objects.get(pk=1)
    online = bool(
        runtime.heartbeat and runtime.heartbeat > timezone.now() - timedelta(seconds=45)
    )
    latest = project.briefs.first()
    return {
        "paused": runtime.paused,
        "online": online,
        "queued": project.briefs.filter(state=Brief.State.QUEUED).count(),
        "review": project.briefs.filter(state=Brief.State.REVIEW).count(),
        "memory": project.facts.filter(active=True).count(),
        "latest": {
            "id": latest.pk,
            "reference": latest.reference,
            "state": latest.state,
        }
        if latest
        else None,
    }


def status_text(project, arabic):
    info = activity(project)
    if arabic:
        state = (
            "عامل المسودات متوقف مؤقتًا."
            if info["paused"]
            else (
                "عامل المسودات يعمل."
                if info["online"]
                else "لا توجد نبضة حديثة للعامل."
            )
        )
        return f"{state} الطلبات المنتظرة {info['queued']}، والمسودات التي تحتاج مراجعتك {info['review']}."
    state = (
        "Drafting is paused."
        if info["paused"]
        else (
            "I'm ready to work."
            if info["online"]
            else "I can't confirm that the worker is online."
        )
    )
    if not info["queued"] and not info["review"]:
        return (
            state
            + " There's nothing in the queue or waiting for review in this project."
        )
    summary = f"{state} This project has {info['queued']} queued and {info['review']} waiting for your review."
    latest = project.briefs.filter(state=Brief.State.REVIEW).first()
    if latest:
        topic = "a test plan" if latest.service == Brief.Service.TESTS else "a document"
        summary += f" The most recent draft for review is {topic}."
    return summary


def existing(project, request_id, prompt, language):
    turn = Turn.objects.filter(request_id=request_id).first()
    if turn and (
        turn.project_id != project.pk
        or turn.prompt != prompt
        or turn.language != language
    ):
        raise services.Conflict("request_id")
    return turn


def reply(
    project, request_id, prompt, language, actor, *, provider="qwen", share_notes=False
):
    previous = existing(project, request_id, prompt, language)
    if previous:
        return previous
    arabic = language == "ar"
    remember = REMEMBER.match(prompt)
    draft = DRAFT.match(prompt)
    source = "workspace"
    facts = []
    brief = None
    if STATUS.fullmatch(prompt):
        kind = "status"
        answer = status_text(project, arabic)
    elif remember:
        kind = "memory"
        note = remember.group(1).strip().rstrip(".")
        if not note or len(note) > 360:
            raise services.Conflict("memory_length")
        answer = (
            "حفظت هذه المعلومة في ذاكرة المشروع. "
            if arabic
            else "I saved this project note: "
        ) + note
    else:
        kind = "draft" if draft else "chat"
        if draft and Runtime.objects.get(pk=1).paused:
            raise services.Conflict("paused")
        # Never hold a transaction or lock across network I/O.
        # The browser can select a mode, never an endpoint or a credential.
        cloud = provider == "dl"
        if not cloud or share_notes:
            facts = list(project.facts.filter(active=True)[:5])
        try:
            answer = inference.generate(
                project,
                prompt,
                language,
                bool(draft),
                facts,
                cloud=cloud,
                share_notes=share_notes,
            )
            source = provider
        except inference.InferenceError as exc:
            if not cloud or str(exc) not in ("unavailable", "unconfigured"):
                raise
            # One local attempt. Do not retry a cloud request or persist a partial turn.
            answer = inference.generate(project, prompt, language, bool(draft), facts)
            source = "fallback"

    with transaction.atomic():
        gate = Runtime.objects.select_for_update().get(pk=1)
        current = Project.objects.select_for_update().get(pk=project.pk)
        previous = existing(current, request_id, prompt, language)
        if previous:
            return previous
        if current.memory_version != project.memory_version:
            raise services.Conflict("stale")
        if (
            kind == "memory"
            and not current.facts.filter(body=note, active=True).exists()
        ):
            services.update_memory(
                current.pk, actor, body=note, source="Owner · Nasaq Studio"
            )
            current.refresh_from_db()
        if kind == "draft":
            if gate.paused:
                raise services.Conflict("paused")
            service = (
                Brief.Service.TESTS
                if re.search(r"test|اختبار", prompt, re.I)
                else Brief.Service.DOCS
            )
            brief, created = services.submit(
                current, f"Studio-{request_id.hex[:12]}", service, prompt, actor
            )
            if not created:
                raise services.Conflict("request_id")
            services.record_draft(brief, current, answer, facts)
        return Turn.objects.create(
            project=current,
            request_id=request_id,
            prompt=prompt,
            reply=answer,
            language=language,
            kind=kind,
            provider=source,
            shared_notes=source == "dl" and share_notes,
            memory_version=current.memory_version,
            brief=brief,
        )
