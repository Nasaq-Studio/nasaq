"""The one page where the owner works with the digital human.

`live` says what matters now. `act` takes every decision. The page sends back the mission
and the move that it showed, so words written for one situation never answer another.
"""

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from . import identity, looks, missions, services, usage
from .errors import describe
from .models import Brief, Lesson, Mission, Move, Runtime
from .services import Conflict
from .views import page

EXAMPLES = (
    (
        "search",
        "دوّر على شغل",
        "دوّر على شغل مناسب، واقرأ الشغلانة كاملة، وقدّم على أنسب واحدة. لو مفيش مناسب قول ليه.",
    ),
    ("doc", "مين مستني رد", "شوف الرسايل والإشعارات، وقولي مين مستني رد مني."),
    ("pen", "راجع عروضي", "راجع العروض اللي قدمتها وقولي وصلت لفين."),
)


def _steps(mission):
    moves = list(mission.moves.all())
    for move in moves:
        move.problem = missions.PROBLEMS.get(move.error, "")
    return moves


def situation():
    """What the page shows now: one state, and what the text box does in it."""
    operator = missions.settings()
    problem = missions.problem(operator) if operator.enabled else ""
    mission = Mission.objects.defer("image").first()
    moves = _steps(mission) if mission else []
    waiting = next((move for move in moves if move.state == "waiting"), None)
    state = mission.state if mission else "idle"
    if state == "waiting":
        state = "ask" if waiting and waiting.kind == Move.Kind.ASK else "approve"
    elif state != "active" and (problem or not operator.enabled):
        state = "setup"
    mode = {"active": "tell", "ask": "answer", "approve": "correct"}.get(state, "start")
    return {
        "state": state,
        "mode": "" if state == "setup" else mode,
        "mission": mission,
        "moves": moves,
        "waiting": waiting,
        "operator": operator,
        "has_models": bool(missions.models()),
        "problem": problem,
        "stopped": describe(
            mission.error if mission else "",
            operator.primary and operator.primary.provider,
        ),
        "sent": [
            move for move in moves if move.detail.get("form") and move.state == "done"
        ],
        "cost": usage.mission_cost(mission) if mission else 0,
        "lessons": Lesson.objects.filter(active=True).count(),
        "examples": EXAMPLES,
        "paused": Runtime.objects.get(pk=1).paused,
        "online": services.worker_online(),
        "name": identity.current().name_ar,
    }


def _look():
    """The appearance to show, and the one that is still being made."""
    active, making = looks.current(), looks.unfinished()
    return {
        "id": active.pk if active else 0,
        "files": looks.describe(active),
        "making": making
        and {"id": making.pk, "state": making.state, "base": looks.files(making.base)},
    }


def owner():
    """The name that the owner wants to be called, if it is written."""
    return (
        get_user_model()
        .objects.values_list("first_name", flat=True)
        .get(username="owner")
    )


def snapshot():
    now = situation()
    mission, waiting = now["mission"], now["waiting"]
    return {
        "state": now["state"],
        "mode": now["mode"],
        # The situation that the owner's next words belong to.
        "mission": mission.pk if mission and now["mode"] not in ("", "start") else "",
        "move": waiting.pk if waiting else "",
        "paused": now["paused"],
        "drafts": Brief.objects.filter(state=Brief.State.REVIEW).count(),
        "look": _look(),
        "steps": render_to_string("desk_steps.html", now),
        "last": mission.pk if mission else "",
        "home": render_to_string("desk_home.html", {"owner": owner()}),
        "head": render_to_string("desk_head.html", now),
        "examples": render_to_string("desk_examples.html", now),
        "screen": render_to_string("desk_screen.html", now),
    }


@never_cache
@require_GET
def live(request):
    return JsonResponse(snapshot())


def _number(value):
    return int(value) if value.isascii() and value.isdigit() else None


@never_cache
@require_POST
def act(request):
    """Every decision of the owner. Answers with the new situation."""
    action, text = request.POST.get("action"), request.POST.get("text", "")
    lesson = request.POST.get("lesson", "")
    pk = _number(request.POST.get("mission", ""))
    move = _number(request.POST.get("move", ""))
    try:
        if action == "start":
            missions.start(text, request.user)
        elif action == "name":
            request.user.first_name = " ".join(text.split())[:30]
            request.user.save(update_fields=["first_name"])
        elif action in ("pause", "resume-worker"):
            services.set_paused(action == "pause", request.user)
        elif pk is None or not Mission.objects.filter(pk=pk).exists():
            return HttpResponseBadRequest()
        elif action == "tell":
            missions.tell(pk, text, lesson)
        elif action == "cancel":
            missions.cancel(pk)
        elif action == "resume":
            missions.resume(pk)
        elif move is None:
            return HttpResponseBadRequest()
        elif action == "approve":
            missions.approve(pk, move, request.user)
        elif action in ("answer", "correct"):
            missions.answer(pk, move, request.user, text, lesson)
        else:
            return HttpResponseBadRequest()
    except Conflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse(snapshot())


@never_cache
@require_GET
def index(request):
    """Earlier missions, and what the owner taught."""
    rows = (
        Mission.objects.defer("image").annotate(number=Count("moves")).order_by("-pk")
    )
    return page(
        request,
        "work.html",
        rows=Paginator(rows, 10).get_page(request.GET.get("page")),
        lessons=Lesson.objects.filter(active=True),
        sent=len(missions.lessons()),
    )


@require_POST
def lessons(request):
    """Add a lesson or retire one."""
    if pk := request.POST.get("retire", ""):
        if _number(pk) is None:
            return HttpResponseBadRequest()
        Lesson.objects.filter(pk=pk).update(active=False)
        messages.success(request, "لن يستخدم هذا الدرس بعد الآن.")
    else:
        try:
            missions.teach(request.POST.get("body", ""))
        except Conflict as exc:
            messages.error(request, str(exc))
        else:
            messages.success(request, "حُفظ الدرس، وسيتبعه من الخطوة التالية.")
    return redirect("work")


@never_cache
@require_GET
def mission(request, pk):
    row = get_object_or_404(Mission.objects.defer("image"), pk=pk)
    operator = missions.settings()
    return page(
        request,
        "mission.html",
        mission=row,
        moves=_steps(row),
        problem=describe(row.error, operator.primary and operator.primary.provider),
        cost=usage.mission_cost(row),
        calls=row.calls.count(),
    )


@never_cache
@require_GET
def image(request, pk, number):
    row = get_object_or_404(Mission, pk=pk)
    if not row.image:
        raise Http404
    return HttpResponse(bytes(row.image), content_type="image/jpeg")
