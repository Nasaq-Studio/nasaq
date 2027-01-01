"""Sign-in through Idenplane. Nasaq itself accepts no password."""

from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_not_required
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.utils.http import urlencode
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_GET
from idenplane.integrations.django import views
from idenplane.integrations.django.backends import IdenplaneBackend
from idenplane.integrations.django.conf import oidc_client
from idenplane.integrations.django.models import Identity
from idenplane.oidc import SignInError

OWNER_ROLE = "nasaq-owner"  # A realm role, given to one person in Idenplane.
OPEN_FOR = 600
SUBMIT_FOR = 1200  # Time to finish a form that was opened in time.


class IdenplaneOwnerBackend(IdenplaneBackend):
    """There is no workspace sharing in this deployment."""

    def user_can_authenticate(self, user):
        return user.username == "owner" and super().user_can_authenticate(user)

    def authenticate(self, request, idenplane=None, **_):
        if idenplane is not None and OWNER_ROLE not in idenplane.roles.realm_roles:
            raise SignInError("not_owner", f"{idenplane.subject} has no {OWNER_ROLE}")
        return super().authenticate(request, idenplane=idenplane)

    def create_user(self, result):
        """Link the first person with the role to the owner, who already exists."""
        owner = get_user_model().objects.select_for_update().get(username="owner")
        if Identity.objects.filter(user=owner, issuer=result.issuer).exists():
            raise SignInError("already_linked", "another identity is the owner")
        return owner


def account(request):
    """Where the owner changes the password, adds a second factor or signs out."""
    return {"account_url": settings.IDENPLANE["ISSUER"] + "/account"}


# LoginRequiredMiddleware would send these to the sign-in page, and so in a circle.
urlpatterns = [
    path("login/", login_not_required(views.login), name="login"),
    path("callback/", login_not_required(views.callback), name="callback"),
    path("logout/", login_not_required(views.logout), name="logout"),
    path(
        "backchannel-logout/",
        login_not_required(views.backchannel_logout),
        name="backchannel_logout",
    ),
]


@never_cache
@login_not_required
@require_GET
def welcome(request):
    """Stay on this site until the owner asks to sign in.

    The studio's background requests notice a redirect to this page. They could not
    follow one to another site.
    """
    if request.user.is_authenticated:
        return redirect("room")
    return render(request, "login.html", {"next": request.GET.get("next", "")})


def confirmed(view):
    """Ask for a recent sign-in before opening or saving sensitive settings."""

    @wraps(view)
    def wrapper(request, *args, **kwargs):
        posted = request.method == "POST"
        sign_in = request.idenplane
        if sign_in and oidc_client().is_recent(
            sign_in.auth_time, SUBMIT_FOR if posted else OPEN_FOR
        ):
            return view(request, *args, **kwargs)
        if posted:
            messages.error(request, "انتهت مدة التأكيد ولم يُحفظ التغيير.")
        query = urlencode({"next": request.get_full_path(), "max_age": OPEN_FOR})
        url = f"{reverse('idenplane:login')}?{query}"
        if request.headers.get("X-Panel"):
            # A background request cannot follow a redirect to another site.
            return JsonResponse({"sign_in": url}, status=401)
        return redirect(url)

    return never_cache(sensitive_post_parameters()(wrapper))
