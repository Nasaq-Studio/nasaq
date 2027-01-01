"""Convert explicit owner requests to local actions; model output is always plain text."""

import re

from django.db import transaction

from . import commands, delegation, identity, inference, memory, services
from .models import Brief, Project, Run, Runtime, Step, Suggestion, Turn


def activity(project):
    runtime = Runtime.objects.get(pk=1)
    latest = project.briefs.first()
    return {
        "paused": runtime.paused,
        "online": services.worker_online(),
        "queued": project.briefs.filter(state=Brief.State.QUEUED).count(),
        "review": project.briefs.filter(state=Brief.State.REVIEW).count(),
        "memory": memory.notes(project).count(),
        "suggested": project.suggestions.filter(state=Suggestion.State.WAITING).count(),
        "latest": {
            "id": latest.pk,
            "reference": latest.reference,
            "state": latest.state,
        }
        if latest
        else None,
        "run": delegation.progress(project),
    }


def team_text(run, arabic):
    """Say what the team is doing now, or nothing."""
    if not run or run["state"] != Run.State.ACTIVE:
        return ""
    done = sum(step["state"] == Step.State.DONE for step in run["steps"])
    current = next(
        (step for step in run["steps"] if step["state"] != Step.State.DONE), None
    )
    names = {
        "plan": ("خطة الطلب", "the plan"),
        "combine": ("تجميع النتائج", "combining the results"),
    }
    if current is None:  # The last step was saved while this was being read.
        return ""
    total = len(run["steps"])
    name = current["agent"] or names[current["kind"]][not arabic]
    if arabic:
        return f" الفريق يعمل على طلبك: اكتمل {done} من {total} خطوات، والآن {name}."
    return f" The team finished {done} of {total} steps. Now: {name}."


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
        state += team_text(info["run"], True)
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
    state += team_text(info["run"], False)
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


def reply(project, request_id, prompt, language, actor, *, entry=None):
    previous = existing(project, request_id, prompt, language)
    if previous:
        return previous
    arabic = language == "ar"
    persona = identity.current()
    names = (persona.name_ar, persona.name_en)
    note = commands.note_in(prompt, names)
    draft = commands.is_draft(prompt, names)
    written = plan = None
    brief = None
    if commands.is_status(prompt, names):
        kind = "status"
        answer = status_text(project, arabic)
    elif note is not None:
        kind = "memory"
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
        facts = list(memory.notes(project))
        if not draft and entry is None:
            written = delegation.respond(project, prompt, language, facts)
        if written is None:
            written = inference.generate(
                project, prompt, language, draft, facts, entry=entry
            )
        if isinstance(written, delegation.Plan):
            kind, plan, written = "team", written, None
            answer = delegation.announcement(plan, language)
        else:
            answer = written.text

    with transaction.atomic():
        gate = Runtime.objects.select_for_update().get(pk=1)
        current = Project.objects.select_for_update().get(pk=project.pk)
        previous = existing(current, request_id, prompt, language)
        if previous:
            return previous
        if current.memory_version != project.memory_version:
            raise services.Conflict("stale")
        if kind == "memory" and not memory.notes(current).filter(body=note).exists():
            services.update_memory(
                current.pk, actor, body=note, source="Owner · Nasaq Studio"
            )
            current.refresh_from_db()
        if kind in ("draft", "team"):
            if kind == "draft" and gate.paused:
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
            if plan:
                delegation.start(brief, current, plan, actor)
            else:
                services.record_draft(brief, current, answer, written.facts)
        model = plan or written
        return Turn.objects.create(
            project=current,
            request_id=request_id,
            prompt=prompt,
            reply=answer,
            language=language,
            kind=kind,
            source=model.source if model else "",
            on_device=bool(model and model.on_device),
            fallback=bool(written and written.fallback),
            shared_notes=plan.shared_notes if plan else bool(written and written.facts),
            memory_version=current.memory_version,
            brief=brief,
        )
