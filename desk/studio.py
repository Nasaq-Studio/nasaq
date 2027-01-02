from uuid import UUID

from django.http import HttpResponse, JsonResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import (
    conversation,
    delegation,
    identity,
    inference,
    providers,
    services,
    speech,
    team,
    voices,
    work,
)
from .forms import OnSiteForm
from .models import Project, Purpose


def serialize(turn):
    return {
        "id": turn.pk,
        "prompt": turn.prompt,
        "reply": turn.reply,
        "language": turn.language,
        "kind": turn.kind,
        "source": turn.source or "Workspace",
        "fallback": turn.fallback,
        "shared_notes": turn.shared_notes,
        "brief": turn.brief_id,
    }


def model_option(entry):
    return {
        "id": entry.pk,
        "title": entry.title,
        "on_device": providers.on_device(entry.provider),
        "share_notes": entry.provider.share_notes,
    }


def defaults():
    """Models that answer when the owner picks none in the studio."""
    chosen = providers.routes()
    result = {
        purpose: model_option(chosen[purpose].primary)
        for purpose in Purpose.values
        if purpose in chosen and providers.usable(chosen[purpose].primary)
    }
    lead = team.orchestrator()
    if lead.enabled:  # It receives the chat instead of the chat model.
        result.pop(Purpose.CHAT, None)
        if providers.usable(lead.primary):
            result[Purpose.CHAT] = model_option(lead.primary)
    return result


@never_cache
@require_GET
def room(request):
    projects = Project.objects.order_by("pk")
    project = (
        get_object_or_404(Project, pk=request.GET["project"])
        if request.GET.get("project", "").isdigit()
        else projects.first()
    )
    persona = identity.current()
    turns = project.turns.all()[:40] if project else ()
    history = [serialize(turn) for turn in reversed(list(turns))]
    return render(
        request,
        "desk.html",
        {
            "now": work.snapshot(),
            "owner": request.user.first_name,
            "project": project,
            "projects": projects,
            "where": OnSiteForm(label_suffix="", auto_id="start-%s"),
            "history": history,
            "models": [model_option(entry) for entry in providers.usable_models()],
            "defaults": defaults(),
            "persona": persona,
            "voice": {
                "name": {"en": persona.name_en, "ar": persona.name_ar},
                "greeting": {"en": persona.greeting_en, "ar": persona.greeting_ar},
                "lines": voices.lines(),
                "titles": voices.titles(),
            },
            "orchestrated": team.orchestrator().enabled,
        },
    )


@never_cache
@require_GET
def status(request, pk):
    data = conversation.activity(get_object_or_404(Project, pk=pk))
    data["defaults"] = defaults()
    data["voices"] = voices.titles()
    return JsonResponse(data)


@require_POST
def control(request, pk):
    """Cancel or continue the project's latest run from the studio."""
    project = get_object_or_404(Project, pk=pk)
    action = {"cancel": delegation.cancel, "continue": delegation.resume}.get(
        request.POST.get("action")
    )
    run = project.runs.first()
    if action is None or run is None or str(run.pk) != request.POST.get("run"):
        return JsonResponse({"error": "run_changed"}, status=409)
    try:
        action(run.pk, request.user)
    except services.Conflict as error:
        return JsonResponse({"error": "run_changed", "detail": str(error)}, status=409)
    return JsonResponse({"run": delegation.progress(project)})


@require_POST
def send(request, pk):
    project = get_object_or_404(Project, pk=pk)
    prompt = request.POST.get("message", "").strip()
    language = request.POST.get("language", "")
    choice = request.POST.get("model", "")
    if not 1 <= len(prompt) <= 1200 or language not in ("ar", "en") or "\x00" in prompt:
        return JsonResponse({"error": "invalid"}, status=400)
    try:
        request_id = UUID(request.POST.get("request_id", ""))
    except ValueError:
        return JsonResponse({"error": "invalid"}, status=400)
    entry = None
    if choice:
        # The browser can pick only a model that the owner enabled.
        entry = next(
            (row for row in providers.usable_models() if str(row.pk) == choice), None
        )
        if entry is None:
            return JsonResponse({"error": "disabled"}, status=409)
    try:
        turn = conversation.reply(
            project,
            request_id,
            prompt,
            language,
            request.user,
            entry=entry,
        )
    except services.Conflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except inference.InferenceError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    return JsonResponse(serialize(turn))


@require_POST
@never_cache
def speak(request):
    """Read one phrase, or with `whole` a full reply. `turn` holds it, if any."""
    language = request.POST.get("language", "")
    turn = request.POST.get("turn", "")
    if language not in ("ar", "en") or not (turn == "" or turn.isdecimal()):
        return JsonResponse({"error": "invalid"}, status=400)
    if request.POST.get("whole"):
        sound, source = voices.recite(
            request.POST.get("text", ""), language, int(turn) if turn else None
        )
        if sound is None:
            return JsonResponse({"error": "phrases", "source": source}, status=409)
        return StreamingHttpResponse(
            sound, content_type="audio/l16; rate=24000", headers={"X-Voice": source}
        )
    try:
        spoken = voices.say(
            request.POST.get("text", ""), language, int(turn) if turn else None
        )
    except speech.SpeechError as exc:
        return JsonResponse(
            {"error": str(exc)}, status=400 if str(exc) == "invalid" else 503
        )
    if spoken.audio is None:
        return JsonResponse({"error": "browser", "source": spoken.source}, status=409)
    return HttpResponse(
        spoken.audio, content_type="audio/wav", headers={"X-Voice": spoken.source}
    )


@require_POST
def hear(request):
    language = request.GET.get("language")
    if (
        language not in ("ar", "en")
        or request.content_type != "application/octet-stream"
    ):
        return JsonResponse({"error": "audio"}, status=400)
    try:
        return JsonResponse({"text": inference.transcribe(request.body, language)})
    except inference.InferenceError as exc:
        return JsonResponse({"error": str(exc)}, status=422)
