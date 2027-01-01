"""His own mailbox, where the sites tell him what is new.

It is opened for reading only, so nothing is marked, moved or sent. Links and codes are
taken out before a model sees a message: they can open an account, and a mission finds
everything on the site itself.
"""

import imaplib
import re
import ssl
from email import message_from_bytes, policy
from html.parser import HTMLParser

from django.db import transaction

from . import vault
from .errors import ERRORS, Conflict
from .models import Event, Inbox, Runtime

AT_ONCE = 5  # Messages in one look.
MOST_BYTES = 60_000  # Of one message.
TEXT = 1500
WAIT = 20
LINK = re.compile(r"(?:https?://|www\.)\S+", re.I)
SECRET = re.compile(
    r"\b(?:codes?|otp|pin|pass\w*|key|token|secret|security|temporary|one.?time"
    r"|verif\w*|confirm\w*|authenti\w*|sign.?in|log.?in|2fa)\b"
    r"|رمز|كود|تحقق|تأكيد|مؤقت|سري|الدخول|كلمة (?:ال)?(?:مرور|سر)",
    re.I,
)
CODE = re.compile(r"(?<![\w$€£])(?:\d[\d -]{2,10}\d|(?=[A-Z]*\d)[A-Z0-9]{5,12})(?!\w)")


class MailError(Exception):
    """`code` is safe to show and store."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


def settings():
    return Inbox.objects.filter(pk=1).first() or Inbox(enabled=False)


def _open(row):
    password = vault.unseal(row.sealed_password, "mail", f"{row.host}:{row.port}")
    try:
        box = imaplib.IMAP4_SSL(
            row.host,
            row.port,
            ssl_context=ssl.create_default_context(),
            timeout=WAIT,
        )
    except (OSError, imaplib.IMAP4.error, ValueError):
        raise MailError("mail_down") from None
    try:
        box.login(row.username, password)
    except (imaplib.IMAP4.abort, OSError):
        box.shutdown()
        raise MailError("mail_down") from None
    except (imaplib.IMAP4.error, ValueError):
        box.shutdown()
        raise MailError("mail_login") from None
    return box


def _number(box, name):
    found = box.response(name)[1]
    return int(found[0]) if found and found[0] else 0


class _Words(HTMLParser):
    """The text of a message that has no plain part."""

    def __init__(self):
        super().__init__()
        self.words, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        self.hidden += tag in ("style", "script", "title")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title") and self.hidden:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden:
            self.words.append(data)


def describe(raw):
    """Return the sender, the subject and the start of the text, without secrets."""
    try:
        message = message_from_bytes(raw, policy=policy.default)
        sender, subject = str(message["from"] or ""), str(message["subject"] or "")
        part = message.get_body(("plain", "html"))
        text = part.get_content() if part else ""
        if part and part.get_content_subtype() == "html":
            words = _Words()
            words.feed(text)
            text = " ".join(words.words)
    except Exception:  # Strangers write these, and the parser trusts their headers.
        return {"from": "", "subject": "", "text": "(unreadable)"}
    secret = SECRET.search(f"{sender} {subject} {text}")

    def clean(value, most):
        value = LINK.sub("(link)", " ".join(value.split()))
        return (CODE.sub("(hidden)", value) if secret else value)[:most]

    return {
        "from": clean(sender, 200),
        "subject": clean(subject, 300),
        "text": clean(text, TEXT),
    }


def read(row):
    """Return the numbering of the mailbox, and (number, message) for what is new.

    On the first look there is nothing new, only the place to go on from.
    """
    box = _open(row)
    try:
        if box.select("INBOX", readonly=True)[0] != "OK":
            raise MailError("mail_down")
        numbering, following = _number(box, "UIDVALIDITY"), _number(box, "UIDNEXT")
        if row.numbering != numbering:
            return numbering, [(max(following - 1, 0), None)]
        found = box.uid("search", None, f"UID {row.last + 1}:*")[1]
        # A range that is past the end gives the last message again.
        numbers = sorted(n for n in map(int, (found[0] or b"").split()) if n > row.last)
        rows = []
        for number in numbers[:AT_ONCE]:
            done, parts = box.uid(
                "fetch", str(number), f"(BODY.PEEK[]<0.{MOST_BYTES}>)"
            )
            if done != "OK":
                raise MailError("mail_down")
            raw = next((part[1] for part in parts if isinstance(part, tuple)), None)
            if raw is not None:  # It was deleted meanwhile.
                rows.append((number, describe(raw)))
        return numbering, rows
    except (imaplib.IMAP4.error, OSError, ValueError, IndexError, TypeError):
        raise MailError("mail_down") from None
    finally:
        try:
            box.logout()
        except (imaplib.IMAP4.error, OSError):
            box.shutdown()


def _check(row):
    """Sign in once, so that the owner hears about a mistake while he is here."""
    try:
        read(row)
    except MailError as exc:
        raise Conflict(ERRORS[exc.code]) from None


def save(actor, *, host, port, username, password="", enabled):
    row, host = settings(), host.strip().lower()
    moved = (host, port, username) != (row.host, row.port, row.username)
    if moved:
        row.sealed_password, row.numbering, row.last = "", None, 0
    row.host, row.port, row.username, row.enabled = host, port, username, enabled
    if password:
        row.sealed_password = vault.seal(password, "mail", f"{host}:{port}")
    if enabled:
        if not row.sealed_password:
            raise Conflict("اكتب كلمة مرور الإيميل.")
        _check(row)
    row.error, row.fails, row.retry_at = "", 0, None
    with transaction.atomic():
        Runtime.objects.select_for_update().get(pk=1)
        if not moved:  # The worker may have read on while the sign-in was tried.
            now = settings()
            row.numbering, row.last = now.numbering, now.last
        row.save()
        Event.objects.create(kind=Event.Kind.INBOX_CHANGED, actor=actor)
    return row
