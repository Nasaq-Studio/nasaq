from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import delegation, identity, memory, services, suggestions, usage
from .errors import describe
from .forms import BriefForm, FactForm, ProjectForm, ReviewForm
from .models import Brief, Event, Fact, Project, Run, Runtime, Suggestion


@login_not_required
@require_GET
def health(request):
    ready = Runtime.objects.filter(pk=1).exists()
    return HttpResponse(status=204 if ready else 503)


def page(request, template, **context):
    runtime = Runtime.objects.get(pk=1)
    context["online"] = services.worker_online()
    context.update(runtime=runtime, identity=identity.current())
    return render(request, template, context)


@never_cache
@require_GET
def home(request):
    state = request.GET.get("state", "")
    rows = Brief.objects.select_related("project")
    counts = dict(
        Brief.objects.order_by().values_list("state").annotate(number=Count("pk"))
    )
    if state in Brief.State.values:
        rows = rows.filter(state=state)
    return page(
        request,
        "home.html",
        counts=counts,
        state=state,
        states=Brief.State.choices,
        rows=Paginator(rows, 12).get_page(request.GET.get("page")),
        has_projects=Project.objects.exists(),
    )


@require_http_methods(["GET", "POST"])
def projects(request):
    form = ProjectForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        project, created = services.create_project(
            form.cleaned_data["name"], request.user
        )
        if not created:
            messages.info(request, "المشروع موجود بالفعل.")
        return redirect("memory", pk=project.pk)
    rows = Project.objects.annotate(
        active_count=Count("facts", filter=Q(facts__active=True))
    ).order_by("-pk")
    general = memory.notes(None).count()
    return page(request, "projects.html", rows=rows, form=form, general=general)


@require_http_methods(["GET", "POST"])
def project_memory(request, pk=None):
    """Notes of one project, or the general ones when there is no project."""
    project = get_object_or_404(Project, pk=pk) if pk else None
    form = FactForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            services.update_memory(pk, request.user, **form.cleaned_data)
        except services.Conflict as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "حُفظت الملاحظة.")
            return redirect(request.path)
    everything = list(memory.notes(project))
    own = [fact for fact in everything if fact.project_id == pk]
    sure = {fact.pk for fact in memory.select(everything, "")}
    if len(sure) < len(everything):  # Beyond the pinned ones, the message decides.
        sure = {fact.pk for fact in everything if fact.pinned and fact.pk in sure}
    query = request.GET.get("q", "").strip()[:100]
    used = sum(map(memory.size, everything))
    return page(
        request,
        "memory.html",
        project=project,
        form=form,
        q=query,
        rows=Paginator(memory.search(own, query), 30).get_page(request.GET.get("page")),
        total=len(own),
        shared=len(everything) - len(own),
        waiting={fact.pk for fact in everything} - sure,
        used=used,
        room=memory.OUTSIDE_BYTES,
        local_room=memory.LOCAL_BYTES,
        fits_locally=used <= memory.LOCAL_BYTES,
        suggested=suggestions.waiting(project).select_related("turn")
        if project
        else (),
        suggester=suggestions.settings(),
    )


@require_POST
def suggestion(request, pk):
    row = get_object_or_404(Suggestion, pk=pk)
    action = request.POST.get("action")
    if action not in ("save", "ignore"):
        return HttpResponseBadRequest()
    body = request.POST.get("body", row.body)
    form = FactForm({"body": body, "source": row.source})
    try:
        if action == "save" and not form.is_valid():
            raise services.Conflict("لم يُحفظ الاقتراح. اكتب الملاحظة في 360 حرفًا.")
        suggestions.decide(
            pk,
            request.user,
            action,
            form.cleaned_data["body"] if action == "save" else "",
        )
    except services.Conflict as exc:
        messages.error(request, str(exc))
    else:
        text = "حُفظت الملاحظة." if action == "save" else "تم تجاهل الاقتراح."
        messages.success(request, text)
    return redirect("memory", pk=row.project_id)


@require_POST
def note(request, pk):
    fact = get_object_or_404(Fact, pk=pk)
    action = request.POST.get("action")
    try:
        if action in ("pin", "unpin"):
            services.pin(pk, action == "pin")
        elif action == "retire":
            services.update_memory(fact.project_id, request.user, fact_id=pk)
            messages.success(request, "استُبعدت الملاحظة.")
        elif action == "edit":
            form = FactForm(request.POST)
            if not form.is_valid():
                raise services.Conflict("لم يُحفظ التعديل. اكتب الملاحظة ومصدرها.")
            services.update_memory(
                fact.project_id, request.user, fact_id=pk, **form.cleaned_data
            )
            messages.success(request, "حُفظ التعديل.")
        else:
            return HttpResponseBadRequest()
    except services.Conflict as exc:
        messages.error(request, str(exc))
    if fact.project_id:
        return redirect("memory", pk=fact.project_id)
    return redirect("general-memory")


@require_http_methods(["GET", "POST"])
def new(request):
    if not Project.objects.exists():
        messages.info(request, "أنشئ مشروعًا أولًا ليحصل الطلب على ذاكرة مستقلة.")
        return redirect("projects")
    form = BriefForm(
        request.POST or None, initial={"project": request.GET.get("project")}
    )
    if request.method == "POST" and form.is_valid():
        try:
            brief, created = services.submit(**form.cleaned_data, actor=request.user)
        except services.Conflict as exc:
            form.add_error("reference", str(exc))
        else:
            if not created:
                messages.info(request, "هذا الطلب مسجّل بالفعل. فتحنا النسخة المحفوظة.")
            return redirect("detail", pk=brief.pk)
    return page(request, "new.html", form=form)


@never_cache
@require_GET
def detail(request, pk):
    brief = get_object_or_404(Brief.objects.select_related("project"), pk=pk)
    drafts = list(brief.drafts.prefetch_related("evidence"))
    latest = drafts[0] if drafts else None
    run = brief.runs.first()
    steps = list(run.steps.select_related("agent__primary__provider")) if run else []
    for step in steps:
        step.problem = step.error and describe(
            step.error,
            step.agent and step.agent.primary and step.agent.primary.provider,
        )
    working = bool(run and run.state == Run.State.ACTIVE)
    return page(
        request,
        "detail.html",
        brief=brief,
        draft=latest,
        older=drafts[1:],
        stale=latest and services.is_stale(latest, brief.project),
        events=brief.events.select_related("actor"),
        run=run,
        steps=steps,
        working=working,
        # The live page replaces itself only when something here changes.
        version="-".join(
            [
                brief.state,
                str(bool(services.worker_online())),
                str(Runtime.objects.get(pk=1).paused),
                *(f"{step.pk}{step.state}" for step in steps),
            ]
        ),
        run_cost=usage.run_cost(run) if run else 0,
    )


@require_POST
def decide(request, pk):
    get_object_or_404(Brief, pk=pk)
    form = ReviewForm(request.POST)
    if not form.is_valid():
        return HttpResponseBadRequest("بيانات المراجعة غير صالحة.")
    try:
        services.review(pk, actor=request.user, **form.cleaned_data)
    except services.Conflict as exc:
        return render(
            request, "conflict.html", {"message": str(exc), "pk": pk}, status=409
        )
    messages.success(request, "سُجّل القرار محليًا. لم تُرسل أي رسالة.")
    return redirect("detail", pk=pk)


@require_POST
def team_control(request, pk):
    run = get_object_or_404(Run, pk=pk)
    action = {"cancel": delegation.cancel, "continue": delegation.resume}.get(
        request.POST.get("action")
    )
    if action is None:
        return HttpResponseBadRequest()
    try:
        action(run.pk, request.user)
    except services.Conflict as exc:
        messages.error(request, str(exc))
    return redirect("detail", pk=run.brief_id)


@require_POST
def control(request):
    mode = request.POST.get("mode")
    if mode not in ("pause", "resume"):
        return HttpResponseBadRequest()
    services.set_paused(mode == "pause", request.user)
    return redirect("home")


@require_GET
def events(request):
    rows = Event.objects.select_related(
        "actor", "project", "brief", "provider", "agent"
    )
    return page(
        request,
        "events.html",
        rows=Paginator(rows, 30).get_page(request.GET.get("page")),
    )
