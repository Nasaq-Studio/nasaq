"""Recognize the owner's explicit requests, including everyday Arabic spellings."""

import re
import unicodedata
from functools import lru_cache

_LETTERS = str.maketrans("أإآٱىة’", "اااايه'")
_POLITE = (
    r"(?:(?:hey |يا )?(?:NAMES)[\s،,]+)?(?:(?:لو سمحت|من فضلك|ممكن|please)[\s،,]+)?"
)
_REMEMBER = (
    _POLITE + r"(?:"
    r"remember(?: that)?[\s:،,]+"
    r"|(?:تذكري?|افتكري?)(?:\s?لي)?[\s:،,]+(?:ان\s+)?"
    # These verbs have other everyday uses, so they need an explicit "that" or "note".
    r"|(?:احفظ|سجل|ما\s?تنساش|متنساش|ما\s?تنسيش|متنسيش|لا تنس[يى]?)(?:\s?لي)?\s+"
    r"(?:ان\s+|(?:ال)?(?:ملاحظه|معلومه)(?:\s+(?:ان|دي)(?=[\s:،,]))?[\s:،,]+)"
    r")(?P<body>.+)"
)
_DRAFT = (
    _POLITE + r"(?:"
    r"(?:draft|prepare a draft|write a draft)"
    r"|(?:(?:عايزك|عاوزك|اريدك ان)\s+)?(?:[ات]كتب|[ت]?جهز|[ات]عمل|[ت]?حضر|[ات]عد)"
    r"(?:ي?\s?لي|ي|\s?لنا)?\s+(?:ال)?مسوده"
    r"|(?:عايز|عاوز|محتاج|اريد)\s+مسوده"
    r")[\s:،,]+(?P<body>.+)"
)
_STATUS = (
    r"(?:(?:hey |يا )?(?:NAMES)[,،]? )?(?:"
    r"status|work status|what(?:'s| is) (?:your status|going on)"
    r"|what (?:are you|have you been) (?:working on|doing)|what did you do"
    r"|ماذا تفعل|(?:انتي? )?(?:بتعملي?|شغاله? علي|بتشتغلي? علي) ايه|(?:ما |ايه )?حاله العمل"
    r")(?: (?:now|today|right now|الان|دلوقتي|حاليا|اليوم|النهارده))?[\s.!?؟]*"
)
APP = ("نسق", "nasaq")  # Always understood, whatever the persona's name is.


def _normalize(text):
    """Fold spelling variants. Also map each kept character to its original index."""
    kept = [
        (char, index)
        for index, char in enumerate(text)
        if char != "\u0640" and unicodedata.category(char) != "Mn"
    ]
    folded = "".join(char for char, _ in kept).translate(_LETTERS)
    return folded, [index for _, index in kept]


@lru_cache(maxsize=32)
def _compiled(pattern, names):
    folded = {_normalize(name)[0].strip() for name in (*APP, *names)} - {""}
    # The longest first, so that one name can begin with another.
    options = "|".join(re.escape(x) for x in sorted(folded, key=len, reverse=True))
    return re.compile(pattern.replace("NAMES", options), re.I | re.S)


def is_status(prompt, names=()):
    return bool(_compiled(_STATUS, names).fullmatch(_normalize(prompt)[0]))


def is_draft(prompt, names=()):
    return bool(_compiled(_DRAFT, names).fullmatch(_normalize(prompt)[0]))


def note_in(prompt, names=()):
    """Return the note exactly as written, or None. A question is never a note."""
    folded, positions = _normalize(prompt)
    match = _compiled(_REMEMBER, names).fullmatch(folded)
    if not match or folded.rstrip(" .!").endswith(("?", "؟")):
        return None
    return prompt[positions[match.start("body")] :].strip().rstrip(".")
