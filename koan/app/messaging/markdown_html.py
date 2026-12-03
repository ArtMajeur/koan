"""Translate the outbound Markdown subset into HTML for Telegram and Matrix.

Outbound text is Markdown (specs/components/bridge.md, "Outbound text is
Markdown; each provider renders it"). Slack and Discord render it natively.
Telegram and Matrix do not, but both accept a small HTML subset, so this
module converts the subset the formatter emits:

- ``**bold**`` → ``<b>``; an ATX heading also becomes a ``<b>`` line
- ``[label](https://…)`` → ``<a href>``
- `` `code` `` → ``<code>``; fenced blocks → ``<pre>``

List markers stay as text: neither platform renders a list element in chat.

Every rule acts on an opening *and* a closing marker at word boundaries, so
``__init__.py``, ``__main__``, ``**kwargs`` and ``x**2`` pass through as
text. Everything that is not converted is HTML-escaped, which means every
tag in the output came from this module — :func:`html_to_plain` relies on it.
"""

import html
import re
from typing import Optional

_FENCE = "```"

_HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
_INLINE_CODE_RE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
# Paired ``**`` only. Neither marker may touch a word character on its outer
# side (``x**2`` stays), the content hugs both markers (``f(a, **kw)`` stays:
# no closer follows) and never spans another ``**``, so ``**kwargs and **Bold**``
# bolds only ``Bold``.
_BOLD_RE = re.compile(
    r"(?<![\w*])\*\*(?=\S)((?:(?!\*\*).)+?)(?<=\S)\*\*(?![\w*])"
)

_ANCHOR_RE = re.compile(r'<a href="([^"]*)">(.*?)</a>', re.DOTALL)
_TAG_RE = re.compile(r"</?(?:b|code|pre)>")


def markdown_to_html(text: str) -> Optional[str]:
    """Render the Markdown subset in ``text`` as Telegram/Matrix HTML.

    Returns:
        The HTML, or ``None`` when ``text`` holds nothing to render. The
        caller then sends ``text`` unchanged as plain text.
    """
    parts = text.split(_FENCE)
    if len(parts) % 2 == 0:
        # An odd number of fences: the last one has no partner, keep it as text.
        parts = parts[:-2] + [parts[-2] + _FENCE + parts[-1]]
    rendered = "".join(
        _render_code_block(part) if i % 2 else _render_prose(part)
        for i, part in enumerate(parts)
    )
    if rendered == html.escape(text):
        return None
    return rendered


def html_to_plain(markup: str) -> str:
    """Turn HTML from :func:`markdown_to_html` back into readable plain text.

    A link keeps its target as ``label (url)``. Used when a platform rejects
    the HTML and for Matrix's plain-text ``body``.
    """
    def _anchor(m: "re.Match") -> str:
        url, label = m.group(1), m.group(2)
        return label if label == url else f"{label} ({url})"

    text = _ANCHOR_RE.sub(_anchor, markup)
    return html.unescape(_TAG_RE.sub("", text))


def _render_code_block(part: str) -> str:
    """Render the text between two fences as a ``<pre>`` block."""
    content = part
    if content and not content.startswith("\n"):
        first_newline = content.find("\n")
        # A first line made only of letters is a language tag (```python).
        if first_newline >= 0 and content[:first_newline].strip().isalpha():
            content = content[first_newline + 1:]
    code = html.escape(content.strip("\n"))
    return f"<pre>{code}</pre>"


def _render_prose(part: str) -> str:
    """Render text outside code blocks, one line at a time."""
    return "\n".join(_render_line(line) for line in part.split("\n"))


def _render_line(line: str) -> str:
    heading = _HEADING_RE.match(line)
    if heading:
        # Drop inner bold markers so a heading never nests <b> in <b>.
        content = _BOLD_RE.sub(r"\1", heading.group(1))
        return f"<b>{_render_inline(content)}</b>"
    return _render_inline(line)


def _render_inline(line: str) -> str:
    """Render code spans, then links and bold in the text between them."""
    pieces = _INLINE_CODE_RE.split(line)
    out = []
    for i, piece in enumerate(pieces):
        if i % 2:
            out.append(f"<code>{html.escape(piece)}</code>")
            continue
        escaped = html.escape(piece)
        escaped = _LINK_RE.sub(r'<a href="\2">\1</a>', escaped)
        out.append(_BOLD_RE.sub(r"<b>\1</b>", escaped))
    return "".join(out)
