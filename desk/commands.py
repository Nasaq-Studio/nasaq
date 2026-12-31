"""Recognize the owner's explicit requests, including everyday Arabic spellings."""

import re
import unicodedata

_LETTERS = str.maketrans("أإآٱىة’", "اااايه'")
_POLITE = (
    r"(?:(?:يا )?(?:نسق|nasaq)[\s،,]+)?(?:(?:لو سمحت|من فضلك|ممكن|please)[\s،,]+)?"
)
_REMEMBER = re.compile(
    rf"{_POLITE}(?:"
    r"remember(?: that)?[\s:،,]+"
    r"|(?:تذكري?|افتكري?)(?:\s?لي)?[\s:،,]+(?:ان\s+)?"
    # These verbs have other everyday uses, so they need an explicit "that" or "note".
    r"|(?:احفظ|سجل|ما\s?تنساش|متنساش|لا تنس[يى]?)(?:\s?لي)?\s+"
    r"(?:ان\s+|(?:ال)?(?:ملاحظه|معلومه)(?:\s+(?:ان|دي)(?=[\s:،,]))?[\s:،,]+)"
    r")(?P<body>.+)",
    re.I | re.S,
)
_DRAFT = re.compile(
    rf"{_POLITE}(?:"
    r"(?:draft|prepare a draft|write a draft)"
    r"|(?:(?:عايزك|عاوزك|اريدك ان)\s+)?(?:[ات]كتب|[ت]?جهز|[ات]عمل|[ت]?حضر|[ات]عد)"
    r"(?:\s?لي|ي|\s?لنا)?\s+(?:ال)?مسوده"
    r"|(?:عايز|عاوز|محتاج|اريد)\s+مسوده"
    r")[\s:،,]+(?P<body>.+)",
    re.I | re.S,
)
_STATUS = re.compile(
    r"(?:(?:hey |يا )?(?:nasaq|نسق)[,،]? )?(?:"
    r"status|work status|what(?:'s| is) (?:your status|going on)"
    r"|what (?:are you|have you been) (?:working on|doing)|what did you do"
    r"|ماذا تفعل|(?:انت )?(?:بتعمل|شغال علي|بتشتغل علي) ايه|(?:ما |ايه )?حاله العمل"
    r")(?: (?:now|today|right now|الان|دلوقتي|حاليا|اليوم|النهارده))?[\s.!?؟]*",
    re.I,
)


def _normalize(text):
    """Fold spelling variants. Also map each kept character to its original index."""
    kept = [
        (char, index)
        for index, char in enumerate(text)
        if char != "\u0640" and unicodedata.category(char) != "Mn"
    ]
    folded = "".join(char for char, _ in kept).translate(_LETTERS)
    return folded, [index for _, index in kept]


def is_status(prompt):
    return bool(_STATUS.fullmatch(_normalize(prompt)[0]))


def is_draft(prompt):
    return bool(_DRAFT.fullmatch(_normalize(prompt)[0]))


def note_in(prompt):
    """Return the note exactly as written, or None. A question is never a note."""
    folded, positions = _normalize(prompt)
    match = _REMEMBER.fullmatch(folded)
    if not match or folded.rstrip(" .!").endswith(("?", "؟")):
        return None
    return prompt[positions[match.start("body")] :].strip().rstrip(".")
