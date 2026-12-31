"""Show model text as formatted HTML without letting it add anything active.

Raw HTML is escaped. Links and images stay as written, so a model cannot hide an
address behind a label or make the browser load something.
"""

import re

from markdown_it import MarkdownIt

_parser = (
    MarkdownIt("commonmark", {"html": False, "breaks": True})
    .enable("table")
    # `reference` would hide a line, and `code` would reformat indented prose.
    .disable(["image", "link", "autolink", "reference", "code"])
)


def _line_break(state, silent):
    """Accept <br>, which models use inside tables. It is the only tag allowed."""
    match = _BREAK.match(state.src, state.pos)
    if not match:
        return False
    if not silent:
        state.push("hardbreak", "br", 0)
    state.pos = match.end()
    return True


_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_parser.inline.ruler.before("html_inline", "line_break", _line_break)


def render(text):
    tokens = _parser.parse(text)
    for token in tokens:
        # Only the outer block: "auto" ignores text inside a child with its own dir,
        # which would lay out an Arabic table from left to right.
        if token.level == 0 and token.nesting == 1:
            token.attrSet("dir", "auto")
        if token.type in ("heading_open", "heading_close"):
            # The page has its own h1 and h2.
            token.tag = f"h{min(int(token.tag[1]) + 2, 6)}"
    return _parser.renderer.render(tokens, _parser.options, {})
