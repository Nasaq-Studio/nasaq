"""The one page where the owner works with the digital human.

`live` says what matters now. `act` takes every decision. The page sends back the mission
and the move that it showed, so words written for one situation never answer another.
"""

from datetime import timedelta
from io import BytesIO

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db.models import Count
from django.http import (
    FileResponse,
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from . import (
    files,
    identity,
    inbox,
    looks,
    missions,
    permits,
    routines,
    services,
    sites,
    usage,
    watching,
)
from .errors import describe
from .forms import OnSiteForm, RoutineForm, WatcherForm, WatchForm
from .models import (
    Brief,
    File,
    Lesson,
    Mission,
    Move,
    Notice,
    Permit,
    Routine,
    Runtime,
    Watch,
)
from .services import Conflict
from .views import page

ASKS = (Move.Kind.ASK, Move.Kind.CODE)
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
    held = {row.pk: row for row in mission.files.all()}
    for move in moves:
        move.problem = missions.PROBLEMS.get(move.error, "")
        # A form holds several, a step makes or brings one.
        given = move.detail.get("files", []) if move.detail.get("form") else []
        given = given or [move.detail.get("file")]
        move.files = [held[pk] for pk in given if pk in held]
    return moves


def _today():
    """What he finished and sent in the last day."""
    since = timezone.now() - timedelta(days=1)
    done = Mission.objects.filter(state="done", moves__kind="finish")
    sent = Move.objects.filter(
        created_at__gte=since, kind="click", state="done", detail__has_key="form"
    )
    return {
        "done": done.filter(moves__created_at__gte=since).distinct().count(),
        "sent": sent.count(),
    }


def situation():
    """What the page shows now: one state, and what the text box does in it."""
    operator = missions.settings()
    problem = missions.problem(operator) if operator.enabled else ""
    started = Mission.objects.defer("image").exclude(state="queued")
    mission = started.filter(state__in=Mission.OPEN).first() or started.first()
    moves = _steps(mission) if mission else []
    waiting = next((move for move in moves if move.state == "waiting"), None)
    if waiting and waiting.detail.get("form"):
        waiting.numbers = permits.preview(waiting.detail["form"], mission.site)
    state = mission.state if mission else "idle"
    if state == "waiting":
        state = "ask" if waiting and waiting.kind in ASKS else "approve"
    elif state != "active" and (problem or not operator.enabled):
        state = "setup"
    mode = {"active": "tell", "ask": "answer", "approve": "correct"}.get(state, "start")
    if waiting and waiting.kind == Move.Kind.CODE:
        mode = "code"
    return {
        "state": state,
        "mode": "" if state == "setup" else mode,
        "mission": mission,
        "moves": moves,
        "waiting": waiting,
        "operator": operator,
        "has_models": bool(missions.models()),
        "site": bool(settings.BROWSER_URL),
        "problem": problem,
        "stopped": describe(
            mission.error if mission else "",
            operator.primary and operator.primary.provider,
        ),
        "sent": [
            move for move in moves if move.detail.get("form") and move.state == "done"
        ],
        "cost": usage.mission_cost(mission) if mission else 0,
        "lessons": Lesson.objects.filter(active=True, watching=False).count(),
        "noticed": mission and mission.notices.first(),
        "unread": list(watching.unread()[:2]),
        "watching": watching.settings().enabled
        and Watch.objects.filter(state="active").count(),
        "examples": EXAMPLES,
        "line": Mission.objects.filter(state="queued").count(),
        "today": _today(),
        "next": Routine.objects.filter(active=True).first(),
        "permits": Permit.objects.filter(active=True).count(),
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
        "notice": now["unread"][0].pk if now["unread"] else 0,
        "notice_text": now["unread"][0].text if now["unread"] else "",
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


def _site(request):
    """The site that the owner chose, or none when the page did not ask."""
    pk = _number(request.POST.get("site", ""))
    return get_object_or_404(sites.listed(), pk=pk) if pk is not None else None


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
            missions.start(text, request.user, _site(request))
        elif action == "name":
            request.user.first_name = " ".join(text.split())[:30]
            request.user.save(update_fields=["first_name"])
        elif action in ("pause", "resume-worker"):
            services.set_paused(action == "pause", request.user)
        elif action == "read":
            # Only what the page showed.
            watching.unread().filter(pk=_number(text)).update(read=True)
        elif pk is None or not Mission.objects.filter(pk=pk).exists():
            return HttpResponseBadRequest()
        elif action == "tell":
            missions.tell(pk, text, lesson)
        elif action == "cancel":
            missions.cancel(pk)
        elif action == "retry":
            missions.retry(pk)
        elif action == "resume":
            missions.resume(pk)
        elif move is None:
            return HttpResponseBadRequest()
        elif action == "approve":
            always = request.POST.get("always") == "1"
            missions.approve(pk, move, request.user, always)
        elif action == "code":
            missions.give_code(pk, move, text)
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
        Mission.objects.defer("image")
        .select_related("site")
        .annotate(number=Count("moves"))
        .prefetch_related("notices")
        .order_by("-pk")
    )
    return page(
        request,
        "work.html",
        rows=Paginator(rows, 10).get_page(request.GET.get("page")),
        lessons=Lesson.objects.filter(active=True, watching=False),
        sent=len(missions.lessons()),
        where=OnSiteForm(label_suffix=""),
    )


@require_POST
def queue(request):
    """Add a mission from the list. It starts when the work before it ends."""
    try:
        goal = request.POST.get("goal", "")
        row = missions.start(goal, request.user, _site(request))
    except Conflict as exc:
        messages.error(request, str(exc))
    else:
        waits = row.state == Mission.State.QUEUED
        messages.success(
            request, "اتحطت في الدور." if waits else "بدأت. تقدر تتابعها من المكتب."
        )
    return redirect("work")


@require_POST
def unqueue(request, pk):
    get_object_or_404(Mission, pk=pk, state="queued")
    missions.cancel(pk)
    messages.success(request, "اتشالت من الدور.")
    return redirect("work")


@never_cache
@require_http_methods(["GET", "POST"])
def schedule(request):
    """Goals that start by themselves."""
    form = RoutineForm(label_suffix="")
    if remove := request.POST.get("remove", ""):
        if _number(remove) is None:
            return HttpResponseBadRequest()
        routines.remove(int(remove), request.user)
        messages.success(request, "اتلغى الموعد.")
        return redirect("routines")
    if request.method == "POST":
        form = RoutineForm(request.POST, label_suffix="")
        if form.is_valid():
            try:
                routines.add(**form.cleaned_data, actor=request.user)
            except Conflict as exc:
                form.add_error(None, str(exc))
            else:
                messages.success(request, "اتحفظ الموعد.")
                return redirect("routines")
    rows = Routine.objects.filter(active=True).annotate(runs=Count("missions"))
    rows = rows.select_related("site")
    enabled = missions.settings().enabled
    return page(request, "routines.html", form=form, rows=rows, enabled=enabled)


def _watch_action(request, action, pk):
    """Do what one button says. Return the words that confirm it, or nothing."""
    actor = request.user
    if action == "explore":
        watching.explore(actor, _site(request))
        return "هيستكشف الموقع ويقترح عليك هنا. تقدر تتابعه من المكتب."
    if action == "check":
        watching.check_now()
        return "هيبص خلال ثواني."
    if action == "accept":
        pks = [_number(value) for value in request.POST.getlist("page")]
        pks = [value for value in pks if value]
        if not pks:
            raise Conflict("علّم على صفحة واحدة على الأقل.")
        watching.accept(pks, actor)
        return "تمام، بدأ يتابعهم."
    if pk is None:
        return ""
    if action == "remove":
        watching.remove(pk, actor)
        return "مش هيتابعها تاني."
    if action == "calm":
        watching.calm(pk)
        return "هياخد باله من كل حاجة في الصفحة دي تاني."
    if action == "forget":
        Lesson.objects.filter(pk=pk, watching=True).update(active=False)
        return "اتشالت القاعدة."
    if action in watching.RULES:
        get_object_or_404(Notice, pk=pk)
        watching.teach(pk, action, actor)
        return "اتعلّمها." if action != "act" else "اتعلّمها، وبدأ فيها."
    return ""


@never_cache
@require_http_methods(["GET", "POST"])
def watch(request):
    """The pages that he keeps an eye on, and what he noticed."""
    row = watching.settings()
    action = request.POST.get("action", "")
    form = WatcherForm(
        request.POST if action == "save" else None,
        entries=missions.models(),
        current=row.primary,
        label_suffix="",
        initial={
            "enabled": row.enabled,
            "every": row.every,
            "primary": row.primary_id,
        },
    )
    page_form = WatchForm(
        request.POST if action == "add" else None, prefix="page", label_suffix=""
    )
    if request.method == "POST":
        filled = {"save": form, "add": page_form}.get(action)
        try:
            if action == "rule":
                missions.teach(request.POST.get("body", ""), watching=True)
                said = "حُفظت القاعدة."
            elif not filled:
                said = _watch_action(
                    request, action, _number(request.POST.get("pk", ""))
                )
                if not said:
                    return HttpResponseBadRequest()
            elif not filled.is_valid():
                said = ""
            elif action == "save":
                watching.save_settings(request.user, **form.cleaned_data)
                said = "اتحفظت."
            else:
                watching.add(**page_form.cleaned_data, actor=request.user)
                said = "اتضافت."
        except Conflict as exc:
            if filled:
                filled.add_error(None, str(exc))
            else:
                messages.error(request, str(exc))
                return redirect("watching")
        else:
            if said:
                messages.success(request, said)
                return redirect("watching")
    notices = Notice.objects.select_related("mission").defer("mission__image")
    notices = list(notices[:30])
    if request.method == "GET":  # The owner is reading them here.
        watching.unread().filter(pk__in=[item.pk for item in notices]).update(read=True)
    pages = list(watching.open_pages().select_related("site"))
    for item in pages:
        item.problem = describe(item.error, None)
    return page(
        request,
        "watching.html",
        form=form,
        page_form=page_form,
        where=OnSiteForm(label_suffix="", auto_id="explore-%s"),
        several=sites.listed().count() > 1,
        stuck=[
            (item.name, describe(item.error, None))
            for item in sites.listed().filter(enabled=True).exclude(error="")
        ],
        inbox=inbox.settings(),
        mail_problem=describe(inbox.settings().error, None),
        row=row,
        problem=describe(row.error, None)
        or (watching.problem(row) if row.enabled else ""),
        active=[item for item in pages if item.state == Watch.State.ACTIVE],
        suggested=[item for item in pages if item.state == Watch.State.SUGGESTED],
        rules=Lesson.objects.filter(active=True, watching=True),
        notices=notices,
    )


@never_cache
@require_http_methods(["GET", "POST"])
def allowed(request):
    """What he sends without asking."""
    if request.method == "POST":
        pk = _number(request.POST.get("permit", ""))
        most = _number(request.POST.get("per_day", ""))
        if pk is None:
            return HttpResponseBadRequest()
        if "remove" in request.POST:
            permits.remove(pk, request.user)
            messages.success(request, "تمام، هيسألك كل مرة.")
        elif most and most <= 100:
            post = request.POST.getlist
            ranges = zip(post("field"), post("least"), post("most"), strict=False)
            try:
                permits.limit(
                    pk, most, [(n, a.strip(), b.strip()) for n, a, b in ranges]
                )
                messages.success(request, "اتحفظت الحدود.")
            except Conflict as exc:
                messages.error(request, str(exc))
        else:
            messages.error(request, "اكتب رقم من 1 لـ 100.")
        return redirect("permits")
    sent = Move.objects.filter(permit__isnull=False).select_related("mission")
    sent = sent.defer("mission__image").order_by("-pk")[:20]
    return page(
        request,
        "permits.html",
        rows=permits.listed(),
        sent=sent,
        several=sites.listed().count() > 1,
    )


@never_cache
@require_GET
def file(request, pk):
    """Always a download. A page that he wrote must not run here."""
    row = get_object_or_404(File, pk=pk)
    return FileResponse(
        BytesIO(row.body),
        as_attachment=True,
        filename=row.name,
        content_type="application/octet-stream",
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
        made=files.latest(row),
    )


@never_cache
@require_GET
def image(request, pk, number):
    row = get_object_or_404(Mission, pk=pk)
    if not row.image:
        raise Http404
    return HttpResponse(bytes(row.image), content_type="image/jpeg")
