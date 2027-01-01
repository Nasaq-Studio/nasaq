"""The owner's view of what the digital human does in its browser."""

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import missions, usage
from .errors import describe
from .forms import MissionForm
from .models import Lesson, Mission
from .services import Conflict
from .views import page


@never_cache
@require_http_methods(["GET", "POST"])
def index(request):
    form = MissionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            row = missions.start(form.cleaned_data["goal"].strip(), request.user)
        except Conflict as exc:
            form.add_error(None, str(exc))
        else:
            return redirect("mission", pk=row.pk)
    operator = missions.settings()
    rows = (
        Mission.objects.defer("image").annotate(number=Count("moves")).order_by("-pk")
    )
    return page(
        request,
        "work.html",
        working=True,
        form=form,
        operator=operator,
        problem=missions.problem(operator) if operator.enabled else "",
        open=Mission.objects.filter(state__in=Mission.OPEN).exists(),
        rows=Paginator(rows, 10).get_page(request.GET.get("page")),
        lessons=Lesson.objects.filter(active=True),
        sent=len(missions.lessons()),
    )


@require_POST
def lessons(request):
    """Add a lesson or retire one."""
    if pk := request.POST.get("retire", ""):
        if not pk.isascii() or not pk.isdigit():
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
    moves = list(row.moves.all())
    for move in moves:
        move.problem = missions.PROBLEMS.get(move.error, "")
    waiting = next((move for move in moves if move.state == "waiting"), None)
    operator = missions.settings()
    return page(
        request,
        "mission.html",
        working=True,
        mission=row,
        moves=moves[::-1],
        waiting=waiting,
        open=row.state in Mission.OPEN,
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


@require_POST
def control(request, pk):
    get_object_or_404(Mission.objects.only("pk"), pk=pk)
    action, move = request.POST.get("action"), request.POST.get("move", "")
    text, keep = request.POST.get("text", ""), "keep" in request.POST
    if action in ("approve", "answer") and not (move.isascii() and move.isdigit()):
        return HttpResponseBadRequest()
    try:
        if action == "approve":
            missions.approve(pk, int(move), request.user)
        elif action == "answer":
            missions.answer(pk, int(move), request.user, text, keep)
        elif action == "tell":
            missions.tell(pk, text, keep)
        elif action == "cancel":
            missions.cancel(pk)
        elif action == "resume":
            missions.resume(pk)
        else:
            return HttpResponseBadRequest()
    except Conflict as exc:
        messages.error(request, str(exc))
    return redirect("mission", pk=pk)
