"""The websites that he may work on, each with an account of its own.

The owner adds every one. The browser opens the addresses written here and nothing else,
and what he may do on one site says nothing about another.
"""

import re
from urllib.parse import urlsplit

from django.db import transaction

from . import providers, vault
from .errors import Conflict
from .models import Event, Mission, Permit, Routine, Runtime, Site, Watch

MOST = 10
NAME = re.compile(r"(?=.{4,190}$)([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*")


def listed():
    return Site.objects.filter(active=True)


def usable():
    return (
        listed().filter(enabled=True).exclude(username="").exclude(sealed_password="")
    )


def origin(text):
    """The scheme and the name alone. A practice site has a name that ends in .test."""
    text = text.strip()
    try:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        name, port = parts.hostname or "", parts.port
    except ValueError:
        name, port = "", None
    practice = name.endswith(".test") and not providers.in_production()
    scheme = "http" if practice else "https"
    # A bare number or a name without a dot would be something inside this computer.
    if not NAME.fullmatch(name) or parts.scheme != scheme:
        raise Conflict("اكتب عنوان الموقع كامل، زي https://example.com")
    if name.endswith((".localhost", ".local", ".internal")):
        raise Conflict("العنوان ده جوه جهازك، مش موقع على الإنترنت.")
    return f"{scheme}://{name}" + (f":{port}" if port and port != 443 else "")


def path(text):
    """A page within a site. The owner may paste all of its address."""
    parts = urlsplit(text.strip())
    found = parts.path + (f"?{parts.query}" if parts.query else "")
    if not found.startswith("/") or found.startswith("//") or len(found) > 190:
        raise Conflict("اكتب صفحة الدخول، زي /login")
    return found


@transaction.atomic
def save(actor, *, pk=None, address, login, hosts="", password="", **values):
    """`values` has the name, the account, what he does there, and whether it is on."""
    Runtime.objects.select_for_update().get(pk=1)
    row = listed().get(pk=pk) if pk else Site()
    if not pk and listed().count() >= MOST:
        raise Conflict(f"أقصى عدد للمواقع {MOST}. شيل واحد الأول.")
    address, login = origin(address), path(login)
    if pk and address != row.address:
        raise Conflict("عنوان الموقع مابيتغيّرش. ضيفه كموقع جديد وشيل القديم.")
    if listed().filter(address=address).exclude(pk=row.pk).exists():
        raise Conflict("الموقع ده موجود بالفعل.")
    row.hosts = sorted({origin(host) for host in hosts.split()} - {address})
    if len(row.hosts) > 10:
        raise Conflict("أقصى عدد للعناوين التانية 10.")
    if pk and values["username"] != row.username:
        _leave(row)
    row.address, row.login = address, login
    for field, value in values.items():
        setattr(row, field, value)
    if password:
        row.sealed_password = vault.seal(password, "browser", address)
    if row.enabled and not (row.username and row.sealed_password):
        raise Conflict("أضف اسم حساب الموقع وكلمة مروره.")
    row.error, row.fails, row.retry_at = "", 0, None  # Try again at once.
    row.save()
    Event.objects.create(kind=Event.Kind.SITE_CHANGED, actor=actor)
    return row


def _leave(row):
    """Forget the account, and what the owner allowed it to send."""
    if row.missions.filter(state__in=Mission.OPEN).exists():
        raise Conflict("فيه مهمة شغالة على الموقع ده. خلّصها أو الغيها الأول.")
    Permit.objects.filter(site=row, active=True).update(active=False)
    row.watches.update(seen=None)  # The pages of another account are all new.
    row.sealed_password = ""


@transaction.atomic
def remove(pk, actor):
    """Forget the account, and end everything that he was allowed to do there."""
    Runtime.objects.select_for_update().get(pk=1)
    row = listed().get(pk=pk)
    _leave(row)
    row.missions.filter(state=Mission.State.QUEUED).delete()
    Routine.objects.filter(site=row, active=True).update(active=False)
    Watch.objects.filter(site=row).update(state=Watch.State.ENDED)
    row.active = row.enabled = False
    row.save()
    Event.objects.create(kind=Event.Kind.SITE_CHANGED, actor=actor)


def session(row):
    """What the browser needs to sign in."""
    return {
        "username": row.username,
        "password": vault.unseal(row.sealed_password, "browser", row.address),
        "site": {"address": row.address, "login": row.login, "hosts": row.hosts},
    }
