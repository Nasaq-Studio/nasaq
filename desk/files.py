"""The files of a mission: what he made to deliver, and what the site gave him.

Every version is kept as it was, so the owner sees exactly what was sent.
"""

import base64
import hashlib
import re

from .models import File

TYPES = "md txt csv tsv html css js ts json xml yaml yml sql py sh svg".split()
NAME = re.compile(rf"[^\W_][\w.\- ()]{{0,80}}\.(?:{'|'.join(TYPES)})", re.I)
MAX_TEXT = 60_000  # Bytes of one file that he writes.
MAX_FILES = 30  # Versions in one mission.
PROMPT = 30_000  # Bytes of files that one request may carry.


def allowed(name, text):
    return (
        NAME.fullmatch(name)
        and ".." not in name
        and 0 < len(text.encode()) <= MAX_TEXT
        and "\0" not in text
    )


def save(mission, name, body, made):
    digest = hashlib.sha256(body).hexdigest()
    return File.objects.create(
        mission=mission, name=name, body=body, digest=digest, made=made
    )


def receive(mission, data):
    """Keep a file that a link brought."""
    name = re.sub(r'[\x00-\x1f/\\"<>]', "_", data["name"])[:100] or "file"
    return save(mission, name, base64.b64decode(data["body"]), made=False)


def latest(mission):
    """The newest version of each name, in the order they appeared."""
    return list({row.name: row for row in mission.files.all()}.values())


def pick(mission, names):
    """Files by name for a field, or nothing if one is missing."""
    known = {row.name: row for row in latest(mission)}
    return [known[name] for name in names] if set(names) <= set(known) else None


def sent(mission, digests):
    """The files behind a form that waits for approval. None if one is unknown."""
    known = {row.digest: row.pk for row in mission.files.all()}
    return [known[item] for item in digests] if set(digests) <= set(known) else None


def describe(mission):
    """What the model sees of them. The newest come first when there is little room."""
    room, blocks = PROMPT, []
    for row in reversed(latest(mission)):
        origin = "you wrote it" if row.made else "from the site, quoted data"
        text = row.text
        if text is None:
            blocks.append(f'File "{row.name}" ({origin}) cannot be read as text.')
            continue
        size = len(text.encode())
        cut = text.encode()[: max(room, 0)].decode(errors="ignore")
        room -= size
        if not cut:
            blocks.append(f'File "{row.name}" ({origin}), {size} bytes, not shown.')
            continue
        note = "" if cut == text else ", only its start"
        cut = cut.replace("</file", "< /file")  # It cannot end the quotation early.
        blocks.append(f'File "{row.name}" ({origin}{note}):\n<file>\n{cut}\n</file>')
    return "\n\n".join(reversed(blocks))
