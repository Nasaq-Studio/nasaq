"""The owner's notes: which ones a model receives, and how they are searched.

A note without a project belongs to every project. Changes go through
`services.update_memory`, which also marks waiting drafts as old.
"""

import math
import re
from collections import Counter

from django.db.models import Q

from .commands import normalize
from .models import Fact

OUTSIDE_BYTES = 16_000
# A local model has a small context. See inference.LOCAL_BYTES.
LOCAL_BYTES = 2_200
_PREFIX = re.compile(r"^(?:[وف]?ال|[وف]?لل|[وفبل](?=\w{3}))(?=\w{2})")


def notes(project):
    """Active notes of this project and of all projects, newest first."""
    return Fact.objects.filter(Q(project=project) | Q(project=None), active=True)


def size(fact):
    return len(fact.body.encode()) + 4  # Quotes and separator.


def _plain(text):
    return normalize(text)[0].lower()


def same(text):
    """Equal for two notes that differ only in spelling or punctuation."""
    return " ".join(re.findall(r"\w+", _plain(text)))


def _pieces(text):
    """Overlapping groups of three letters, so that word endings matter less."""
    words = (_PREFIX.sub("", word) for word in re.findall(r"\w+", _plain(text)))
    return {word[i : i + 3] for word in words for i in range(len(word) - 2)}


def rank(facts, text):
    """Pinned notes first, then those that share words with `text`, then the newest."""
    wanted = _pieces(text)
    found = [_pieces(fact.body) for fact in facts]
    common = Counter(piece for pieces in found for piece in pieces)
    scores = [
        sum(math.log(1 + len(facts) / common[piece]) for piece in wanted & pieces)
        / math.sqrt(len(pieces) or 1)
        for pieces in found
    ]
    order = sorted(
        range(len(facts)), key=lambda i: (not facts[i].pinned, -scores[i], -facts[i].pk)
    )
    return [facts[i] for i in order]


def select(facts, text, on_device=False):
    """Return every note when they fit, otherwise the most useful ones that do."""
    facts = list(facts)
    room = LOCAL_BYTES if on_device else OUTSIDE_BYTES
    if sum(map(size, facts)) <= room:
        return tuple(facts)
    chosen = []
    for fact in rank(facts, text):
        if size(fact) <= room:
            chosen.append(fact)
            room -= size(fact)
    return tuple(chosen)


def search(facts, query):
    """Every word must appear, whatever its Arabic spelling or diacritics."""
    words = _plain(query).split()
    return [
        fact
        for fact in facts
        if all(word in _plain(f"{fact.body} {fact.source}") for word in words)
    ]
