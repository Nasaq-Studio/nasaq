"""Owner screens for providers and models."""

import re
from datetime import timedelta
from functools import wraps
from time import time
from urllib.parse import urlencode

from django.contrib import messages
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET, require_http_methods

from . import (
    gateway,
    identity,
    inference,
    providers,
    services,
    suggestions,
    team,
    usage,
)
from .adapters import ProviderError
from .errors import ERRORS, describe
from .forms import (
    AgentForm,
    ConfirmForm,
    KeyForm,
    ModelForm,
    NewModelForm,
    NewProviderForm,
    OrchestratorForm,
    PersonaForm,
    PersonaTrialForm,
    ProviderForm,
    RouteForm,
    SuggesterForm,
    TaskForm,
    to_usd,
)
from .models import Call, ModelEntry, Persona, Provider, Purpose
from .vault import VaultError
from .views import page

OPEN_FOR = 600
SUBMIT_FOR = 1200  # Time to finish a form that was opened in time.
MAX_FAILURES = 5
LOCKED_FOR = 300
READY = (Provider.Kind.ANTHROPIC, Provider.Kind.OPENAI_COMPATIBLE)


def kinds():
    """Kinds the owner can add here. Subscriptions exist only in development."""
    return READY if providers.in_production() else (*READY, *Provider.SUBSCRIPTIONS)


def confirmed(view):
    """Ask for the password again before opening or saving sensitive settings."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        age = time() - request.session.get("confirmed_at", 0)
        if 0 <= age < (SUBMIT_FOR if request.method == "POST" else OPEN_FOR):
            return view(request, *args, **kwargs)
        if request.method == "POST":
            messages.error(request, "انتهت مدة التأكيد ولم يُحفظ التغيير.")
        query = urlencode({"next": request.get_full_path()})
        return redirect(f"{reverse('portal-confirm')}?{query}")

    return never_cache(sensitive_post_parameters()(wrapper))


@never_cache
@sensitive_post_parameters()
@require_http_methods(["GET", "POST"])
def confirm(request):
    target = request.GET.get("next", "")
    if not target.startswith(reverse("portal")) or not url_has_allowed_host_and_scheme(
        target, allowed_hosts=None
    ):
        target = reverse("portal")
    form = ConfirmForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # One web process serves this deployment, so its memory cache is enough.
        attempts = f"confirm:{request.user.pk}"
        cache.add(attempts, 0, LOCKED_FOR)
        if cache.get(attempts, 0) >= MAX_FAILURES:
            form.add_error(None, "محاولات كثيرة. انتظر خمس دقائق ثم أعد المحاولة.")
        elif request.user.check_password(form.cleaned_data["password"]):
            cache.delete(attempts)
            request.session["confirmed_at"] = time()
            return redirect(target)
        else:
            cache.set(attempts, cache.get(attempts, 0) + 1, LOCKED_FOR)
            form.add_error("password", "كلمة المرور غير صحيحة.")
    return page(request, "confirm.html", form=form)


def portal_page(request, template, **context):
    return page(
        request, template, production=providers.in_production(), portal=True, **context
    )


@never_cache
@require_GET
def index(request):
    rows = list(Provider.objects.prefetch_related("models"))
    for row in rows:
        row.problem = describe(row.test_error, row)
        entries = [entry for entry in row.models.all() if entry.enabled]
        row.active_models = len(entries)
        row.uncapped = any(
            usage.billing(entry) == Call.Billing.API and not usage.priced(entry)
            for entry in entries
        )
        if not row.is_subscription:
            row.spent = usage.committed(row)
            row.capped = row.spent >= row.monthly_limit
            row.near_cap = row.spent * 100 >= row.monthly_limit * 80
    chosen = providers.routes()
    suggester = suggestions.settings()
    uses = [
        {
            "label": purpose.label,
            "route": chosen.get(purpose),
            "usable": purpose in chosen and providers.usable(chosen[purpose].primary),
        }
        for purpose in Purpose
    ]
    return portal_page(
        request,
        "portal.html",
        rows=rows,
        uses=uses,
        suggester=suggester,
        suggester_usable=bool(
            suggester.primary and providers.usable(suggester.primary)
        ),
        can_choose=bool(providers.usable_models()),
    )


@never_cache
@require_GET
def usage_page(request):
    this_month, _ = usage.month()
    start, end = usage.month()
    asked = re.fullmatch(r"(20\d\d)-(0[1-9]|1[0-2])", request.GET.get("month", ""))
    if asked:
        start, end = usage.month(int(asked[1]), int(asked[2]))
    if start > this_month:
        return redirect("usage")
    calls = Paginator(usage.recent(start, end), 25)
    return portal_page(
        request,
        "usage.html",
        start=start,
        previous=start - timedelta(days=1),
        following=end if start < this_month else None,
        items=usage.summary(start, end),
        calls=calls.get_page(request.GET.get("page")),
    )


@confirmed
@require_http_methods(["GET", "POST"])
def routes(request):
    entries = providers.usable_models()
    if not entries:
        messages.error(request, "فعّل بروفايدر وموديلًا واحدًا على الأقل أولًا.")
        return redirect("portal")
    initial = {}
    for purpose, route in providers.routes().items():
        initial[purpose] = route.primary_id
        initial[f"{purpose}_fallback"] = route.fallback_id
    form = RouteForm(request.POST or None, entries=entries, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                for purpose in Purpose.values:
                    fields = (purpose, f"{purpose}_fallback")
                    if any(name in form.changed_data for name in fields):
                        chosen = [form.cleaned_data[name] for name in fields]
                        providers.set_route(request.user, purpose, *chosen)
        except services.Conflict as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "حُفظ الاختيار، ويعمل من الرسالة التالية.")
            return redirect("portal")
    return portal_page(request, "routes.html", form=form)


@confirmed
@require_http_methods(["GET", "POST"])
def create(request):
    kind = request.GET.get("kind", "")
    if kind not in kinds():
        return portal_page(request, "provider_kind.html")
    form = NewProviderForm(request.POST or None, kind=kind)
    if request.method == "POST" and form.is_valid():
        try:
            provider = providers.create(request.user, kind=kind, **form.cleaned_data)
        except (services.Conflict, VaultError) as exc:
            form.add_error(None, problem(exc))
        else:
            messages.success(request, "أُضيف البروفايدر معطّلًا. أضف موديلًا ثم اختبره.")
            return redirect("provider", pk=provider.pk)
    return portal_page(
        request, "provider_new.html", form=form, kind=Provider.Kind(kind).label
    )


def problem(exc):
    if isinstance(exc, ProviderError):
        return ERRORS.get(exc.code, "تعذّر إكمال الطلب.")
    if isinstance(exc, VaultError):
        return (
            "تعذّر استخدام ملف التشفير provider_key. راجع وجوده، "
            "أو أدخل مفتاح البروفايدر من جديد إذا تغيّر الملف."
        )
    return str(exc)


@confirmed
@require_http_methods(["GET", "POST"])
def provider(request, pk):
    row = get_object_or_404(Provider, pk=pk)
    action = request.POST.get("action", "") if request.method == "POST" else ""
    custom_url = row.kind == Provider.Kind.OPENAI_COMPATIBLE
    names = None
    forms = {
        "settings": ProviderForm(
            request.POST if action == "settings" else None,
            custom_url=custom_url,
            subscription=row.is_subscription,
            initial={
                "name": row.name,
                "base_url": row.base_url,
                "monthly_limit": to_usd(row.monthly_limit),
                "share_notes": row.share_notes,
            },
        ),
        "key": KeyForm(request.POST if action == "key" else None),
        "model": NewModelForm(request.POST if action == "model" else None),
    }
    form = forms.get(action)
    if request.method == "POST" and (form is None or form.is_valid()):
        try:
            if action == "settings":
                changed = providers.update(pk, request.user, **form.cleaned_data)
                if changed.base_url != row.base_url:
                    text = "تغيّر العنوان، فعُطّل البروفايدر وحُذف مفتاحه. أدخل المفتاح من جديد."
                    messages.warning(request, text)
                else:
                    messages.success(request, "حُفظت الإعدادات.")
            elif action == "key":
                providers.set_key(pk, request.user, form.cleaned_data["key"])
                messages.success(request, "حُفظ المفتاح مشفرًا. اختبر الاتصال.")
            elif action == "remove-key":
                providers.set_key(pk, request.user, "")
                messages.success(request, "حُذف المفتاح.")
            elif action in ("enable", "disable"):
                providers.set_enabled(pk, request.user, action == "enable")
                messages.success(
                    request,
                    "فُعّل البروفايدر." if action == "enable" else "عُطّل البروفايدر.",
                )
            elif action == "model":
                name = form.cleaned_data["identifier"]
                if row.models.filter(identifier=name).exists():
                    raise services.Conflict("هذا الموديل مضاف بالفعل.")
                entry = providers.save_model(pk, request.user, name)
                return redirect("provider-model", pk=entry.pk)
            elif action == "fetch":
                names = gateway.list_models(row)
                known = set(row.models.values_list("identifier", flat=True))
                names = [name for name in names if name not in known]
                forms["model"] = NewModelForm(names=names)
            else:
                return HttpResponseBadRequest()
        except (services.Conflict, VaultError, ProviderError) as exc:
            if form:
                form.add_error(None, problem(exc))
            else:
                messages.error(request, problem(exc))
                return redirect("provider", pk=pk)
        else:
            if action != "fetch":
                return redirect("provider", pk=pk)
    row.refresh_from_db()
    return portal_page(
        request,
        "provider.html",
        row=row,
        custom_url=custom_url,
        on_device=providers.on_device(row),
        forms=forms,
        names=names,
        blocked=providers.blocked_reason(row),
        missing_key=providers.missing_key(row),
        problem=describe(row.test_error, row),
        models=row.models.all(),
    )


@confirmed
@require_http_methods(["GET", "POST"])
def model(request, pk):
    entry = get_object_or_404(ModelEntry.objects.select_related("provider"), pk=pk)
    action = request.POST.get("action", "") if request.method == "POST" else ""
    form = ModelForm(
        request.POST if action == "save" else None,
        subscription=entry.provider.is_subscription,
        initial={
            "label": entry.label,
            "input_price": to_usd(entry.input_price),
            "output_price": to_usd(entry.output_price),
            "max_output": entry.max_output,
            "enabled": entry.enabled,
        },
    )
    if action == "test":
        try:
            error = gateway.check_connection(entry)
        except (services.Conflict, VaultError) as exc:
            messages.error(request, problem(exc))
        else:
            if error:
                messages.error(
                    request, describe(error, entry.provider) or "فشل الاختبار."
                )
            else:
                messages.success(request, "نجح الاتصال ورد الموديل.")
        return redirect("provider-model", pk=pk)
    if action == "save":
        if form.is_valid():
            providers.save_model(
                entry.provider_id, request.user, entry.identifier, **form.cleaned_data
            )
            messages.success(request, "حُفظ الموديل.")
            return redirect("provider", pk=entry.provider_id)
    elif request.method == "POST":
        return HttpResponseBadRequest()
    return portal_page(request, "provider_model.html", entry=entry, form=form)


@confirmed
@require_http_methods(["GET", "POST"])
def persona_page(request):
    """Edit, try and publish. What was typed is saved only when it is published."""
    latest = identity.current()
    entry = inference.chat_model()
    action = request.POST.get("action", "") if request.method == "POST" else ""
    if request.method == "POST" and action not in ("try", "publish", "restore"):
        return HttpResponseBadRequest()
    form = PersonaForm(
        request.POST if action in ("try", "publish") else None,
        # Validating a model form fills its instance, so `latest` must not be used.
        instance=Persona(**{f: getattr(latest, f) for f in identity.FIELDS}),
        initial={"based_on": latest.pk},
    )
    trial = PersonaTrialForm(request.POST if action == "try" else None)
    answer = trouble = None
    try:
        if action == "restore":
            based_on, pk = (
                request.POST.get(key, "") for key in ("based_on", "version")
            )
            if not (based_on.isdecimal() and pk.isdecimal()):
                return HttpResponseBadRequest()
            get_object_or_404(Persona, pk=pk)
            identity.restore(request.user, int(based_on), int(pk))
        elif action == "publish" and form.is_valid():
            values = dict(form.cleaned_data)
            identity.publish(request.user, values.pop("based_on"), **values)
        elif action == "try" and form.is_valid() and trial.is_valid():
            if entry is None:
                raise services.Conflict("اختر موديلًا للمحادثة أولًا.")
            answer = inference.try_persona(
                form.instance, trial.cleaned_data["message"], entry
            )
    except services.Conflict as exc:
        trouble = str(exc)
    except ProviderError as exc:
        trouble = describe(exc.code, entry.provider) or "تعذّر إكمال الطلب."
    except VaultError as exc:
        trouble = problem(exc)
    else:
        if action == "restore" or (action == "publish" and form.is_valid()):
            messages.success(request, "نُشرت الشخصية. يستخدمها الرد التالي.")
            # The fragment leaves the trial section, so the message is visible.
            return redirect(reverse("persona") + "#top")
    return portal_page(
        request,
        "persona.html",
        form=form,
        trial=trial,
        entry=entry,
        answer=answer,
        tried_with=entry.title if entry else "",
        problem=trouble,
        versions=Persona.objects.exclude(pk=latest.pk)[:20],
    )


@confirmed
@require_http_methods(["GET", "POST"])
def suggester_page(request):
    row = suggestions.settings()
    form = SuggesterForm(
        request.POST or None,
        entries=providers.usable_models(),
        current=row.primary,
        initial={"primary": row.primary_id, "enabled": row.enabled},
    )
    if request.method == "POST" and form.is_valid():
        try:
            suggestions.save_settings(request.user, **form.cleaned_data)
        except services.Conflict as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "حُفظت إعدادات اقتراح الملاحظات.")
            return redirect("suggester")
    return portal_page(
        request,
        "suggest.html",
        form=form,
        row=row,
        usable=bool(row.primary and providers.usable(row.primary)),
        problem=describe(row.error, row.primary.provider if row.primary else None),
    )


def team_view(request, template, **context):
    return portal_page(request, template, team=True, **context)


@never_cache
@require_GET
def team_page(request):
    lead = team.orchestrator()
    rows = list(team.agents())
    for row in rows:
        row.problem = team.unavailable(row, lead)
        row.spare_problem = team.fallback_problem(row, lead)
    return team_view(
        request,
        "team.html",
        lead=lead,
        lead_problem=team.model_problem(lead.primary),
        ready=bool(team.available(lead)),
        rows=rows,
    )


@confirmed
@require_http_methods(["GET", "POST"])
def lead_page(request):
    lead = team.orchestrator()
    form = OrchestratorForm(
        request.POST or None,
        entries=providers.usable_models(),
        lead=lead,
        initial={
            "primary": lead.primary_id,
            "enabled": lead.enabled,
            "max_steps": lead.max_steps,
            "max_cost": to_usd(lead.max_cost),
        },
    )
    if request.method == "POST" and form.is_valid():
        try:
            team.save_orchestrator(request.user, **form.cleaned_data)
        except services.Conflict as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "حُفظت إعدادات الـ Orchestrator.")
            return redirect("team")
    return team_view(request, "orchestrator.html", form=form)


@confirmed
@require_http_methods(["GET", "POST"])
def agent_new(request):
    form = AgentForm(request.POST or None, entries=providers.usable_models())
    if request.method == "POST" and form.is_valid():
        try:
            row = team.save_agent(request.user, **form.cleaned_data)
        except services.Conflict as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "أُضيف الـ Agent معطّلًا. جرّبه ثم فعّله.")
            return redirect("agent", pk=row.pk)
    return team_view(request, "agent.html", form=form)


@confirmed
@require_http_methods(["GET", "POST"])
def agent_page(request, pk):
    row = get_object_or_404(team.agents(), pk=pk)
    action = request.POST.get("action", "") if request.method == "POST" else ""
    form = AgentForm(
        request.POST if action == "save" else None,
        entries=providers.usable_models(),
        agent=row,
        initial={
            "name": row.name,
            "summary": row.summary,
            "instructions": row.instructions,
            "primary": row.primary_id,
            "fallback": row.fallback_id,
        },
    )
    trial = TaskForm(request.POST if action == "try" else None)
    answer = None
    if action == "save" and form.is_valid():
        try:
            team.save_agent(request.user, pk, **form.cleaned_data)
        except services.Conflict as exc:
            form.add_error(None, str(exc))
        else:
            messages.success(request, "حُفظ الـ Agent.")
            return redirect("agent", pk=pk)
    elif action == "try" and trial.is_valid():
        try:
            answer = team.try_agent(row, trial.cleaned_data["task"])
        except ProviderError as exc:
            text = describe(exc.code, row.primary.provider) or "تعذّر إكمال الطلب."
            trial.add_error(None, text)
        except (services.Conflict, VaultError) as exc:
            trial.add_error(None, problem(exc))
    elif action in ("enable", "disable"):
        try:
            team.set_enabled(pk, request.user, action == "enable")
        except services.Conflict as exc:
            messages.error(request, str(exc))
        return redirect("agent", pk=pk)
    elif request.method == "POST" and action not in ("save", "try"):
        return HttpResponseBadRequest()
    lead = team.orchestrator()
    return team_view(
        request,
        "agent.html",
        row=row,
        form=form,
        trial=trial,
        answer=answer,
        model_problem=team.model_problem(row.primary),
        problem=team.unavailable(row, lead),
        spare_problem=team.fallback_problem(row, lead),
    )
