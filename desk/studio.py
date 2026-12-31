from uuid import UUID

from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import conversation, inference, services, speech
from .models import Project


def serialize(turn):
    return {
        "id": turn.pk,
        "prompt": turn.prompt,
        "reply": turn.reply,
        "language": turn.language,
        "kind": turn.kind,
        "provider": turn.provider if turn.kind in ("draft", "chat") else "workspace",
        "shared_notes": turn.shared_notes,
        "brief": turn.brief_id,
    }


@never_cache
@require_GET
def room(request):
    projects = Project.objects.order_by("pk")
    project = (
        get_object_or_404(Project, pk=request.GET["project"])
        if request.GET.get("project", "").isdigit()
        else projects.first()
    )
    if project is None:
        from django.shortcuts import redirect

        return redirect("projects")
    history = [serialize(turn) for turn in reversed(list(project.turns.all()[:40]))]
    return render(
        request,
        "studio.html",
        {
            "project": project,
            "projects": projects,
            "history": history,
            "dl_enabled": bool(inference.dl_key()),
        },
    )


@never_cache
@require_GET
def status(request, pk):
    data = conversation.activity(get_object_or_404(Project, pk=pk))
    data["ready"] = inference.ready()
    data["dl_enabled"] = bool(inference.dl_key())
    return JsonResponse(data)


@require_POST
def send(request, pk):
    project = get_object_or_404(Project, pk=pk)
    prompt = request.POST.get("message", "").strip()
    language = request.POST.get("language", "")
    provider = request.POST.get("provider", "qwen")
    share = request.POST.get("share_notes", "0")
    if (
        provider not in ("qwen", "dl")
        or share not in ("0", "1")
        or (share == "1" and provider != "dl")
    ):
        return JsonResponse({"error": "invalid"}, status=400)
    if not 1 <= len(prompt) <= 1200 or language not in ("ar", "en") or "\x00" in prompt:
        return JsonResponse({"error": "invalid"}, status=400)
    try:
        request_id = UUID(request.POST.get("request_id", ""))
    except ValueError:
        return JsonResponse({"error": "invalid"}, status=400)
    try:
        turn = conversation.reply(
            project,
            request_id,
            prompt,
            language,
            request.user,
            provider=provider,
            share_notes=share == "1",
        )
    except services.Conflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    except inference.InferenceError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    return JsonResponse(serialize(turn))


@require_POST
@never_cache
def speak(request):
    try:
        audio = speech.synthesize(request.POST.get("text", ""))
    except speech.SpeechError as exc:
        return JsonResponse(
            {"error": str(exc)}, status=400 if str(exc) == "invalid" else 503
        )
    return HttpResponse(audio, content_type="audio/wav")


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
