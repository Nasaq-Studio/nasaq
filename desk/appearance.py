"""The screen for the digital human's appearance, and the files that draw it."""

from django.contrib import messages
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import redirect
from django.views.decorators.cache import never_cache
from django.views.decorators.http import (
    require_GET,
    require_http_methods,
    require_POST,
)

from . import looks, providers
from .adapters import picture_type
from .auth import confirmed
from .errors import describe
from .models import Look
from .portal import portal_page
from .services import Conflict


@confirmed
@require_http_methods(["GET", "POST"])
def index(request):
    """Choose a figure, or ask for one painted from a photo."""
    if request.method == "POST":
        try:
            done = _act(request)
        except Conflict as exc:
            messages.error(request, str(exc))
        else:
            if done is None:
                return HttpResponseBadRequest()
            messages.success(request, done)
        return redirect("look")
    active = looks.current()
    painted = list(looks.finished())
    for row in painted:
        row.problem = describe(row.error, row.entry.provider)
        row.files = looks.describe(row)
    worn = looks.DEFAULT if active is None else "" if active.entry_id else active.base
    return portal_page(
        request,
        "look.html",
        figures=[
            {"figure": figure, "files": looks.files(key), "worn": key == worn}
            for key, figure in looks.GALLERY.items()
        ],
        painted=painted,
        busy=looks.unfinished(),
        entries=looks.models(),
        asleep=providers.sleeping_painter(),
        default=looks.DEFAULT,
    )


def _act(request):
    """Carry out one action and return its message, or None if it is unknown."""
    action = request.POST.get("action")
    if action == "choose":
        looks.choose(request.POST.get("base", ""), request.user)
        return "اتغيّر الشكل."
    if action == "create":
        if request.POST.get("mine") != "yes":
            raise Conflict("أكّد إن الصورة صورتك.")
        choice = request.POST.get("entry", "")
        entry = next((row for row in looks.models() if str(row.pk) == choice), None)
        looks.request(
            request.user,
            base=request.POST.get("base", ""),
            entry=entry,
            photo=request.FILES.get("photo"),
            close=request.FILES.get("close"),
        )
        return "بدأ الرسم. بياخد حوالي دقيقتين، وتقدر تكمل شغلك عادي."
    pk = request.POST.get("look", "")
    if not (pk.isascii() and pk.isdigit()):
        return None
    if action == "wear":
        looks.wear(pk, request.user)
        return "اتغيّر الشكل."
    if action == "retry":
        looks.retry(pk)
        return "بيعيد المحاولة."
    if action == "remove":
        looks.remove(pk, request.user)
        return "اتحذف الشكل وصورته."
    return None


TYPES = {"shape": "application/octet-stream"}
# The photos can be read only until the look is ready. Then they are gone.
FILES = ("head", "body", "shape", "portrait", "close")


@require_GET
def file(request, pk, part):
    if part not in FILES:
        raise Http404
    data = Look.objects.filter(pk=pk).values_list(part, flat=True).first()
    if not data:
        raise Http404
    data = bytes(data)
    kind = TYPES.get(part) or f"image/{picture_type(data)}"
    # A ready look never changes. Until then, every drawing can replace an older one.
    ready = Look.objects.filter(pk=pk, state=Look.State.READY).exists()
    age = "private, max-age=31536000, immutable" if ready else "no-store"
    return HttpResponse(data, content_type=kind, headers={"Cache-Control": age})


@never_cache
@require_POST
def fitted(request, pk):
    """The browser's result, or its report that the drawing does not fit."""
    if request.POST.get("error"):
        looks.fail(pk, "no_fit")
        return JsonResponse({"ok": True})
    try:
        looks.finish(
            pk,
            request.user,
            **{part: request.FILES.get(part) for part in FILES if part != "close"},
        )
    except Conflict as exc:
        return JsonResponse({"error": str(exc)}, status=409)
    return JsonResponse({"ok": True, "files": looks.describe(looks.current())})
