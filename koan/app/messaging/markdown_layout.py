"""Layout and splitting of text bound for a Slack Block Kit ``markdown`` block.

Why this exists
---------------
Kōan's missions, skills and reports are authored as *plain-text files*: bare
uppercase section labels, bullet lists glued to the line above them, a closing
sentence glued to the end of a list, and indented trees such as ``/status``.

A live test on 2026-12-03 showed how Slack's ``markdown`` block treats that
text:

- A single newline stays a line break, so plain lines need no change.
- Leading spaces are dropped. Four or more after a blank line start a code
  block. Non-breaking spaces (U+00A0) survive, so indentation is kept with them.
- Standard Markdown rules still apply where two kinds of block meet. A line
  right after a list item or a quote joins that item or quote, and a line
  right after a table becomes a table row. A blank line ends the construct.
- Each message is parsed on its own. A code fence cut across two messages
  renders the second message's code as text and its trailing text as code.

``lay_out_markdown`` adds a blank line only where two kinds of block meet, and
turns the leading spaces of plain lines into non-breaking spaces. Fenced code is
copied through byte-for-byte. The transform is idempotent.

``split_markdown`` cuts long text into messages at line ends, and closes and
reopens a code fence that a cut would split.
"""

import re
from typing import List

NBSP = " "

# A fence line: up to 3 spaces, then 3+ backticks or tildes (the marker).
_FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")

# Block-level starts. Markdown renders each of these on its own line already,
# so they never need a hard break — only surrounding air.
_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s")
_LIST_RE = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s)")
_QUOTE_RE = re.compile(r"^\s{0,3}>")
_TABLE_RE = re.compile(r"^\s*\|")
_RULE_RE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")

# Kinds whose consecutive lines stay adjacent. Slack keeps a lone newline as a
# line break, so a run of plain lines is as tight as a run of list items.
_TIGHT_KINDS = frozenset({"prose", "list", "table", "quote"})


def _next_fence(line: str, open_fence: str) -> str:
    """Return the marker of the fence open after ``line``, or "" if none is.

    A fence closes only on the same character, at least as long, with nothing
    after it. Anything else inside a code block is code.
    """
    match = _FENCE_RE.match(line)
    if not match:
        return open_fence
    marker = match.group(1)
    if not open_fence:
        return marker
    closes = (
        marker[0] == open_fence[0]
        and len(marker) >= len(open_fence)
        and not line[match.end():].strip()
    )
    return "" if closes else open_fence


def _classify(line: str, in_list: bool) -> str:
    """Name the Markdown construct ``line`` begins.

    ``in_list`` lets an indented continuation line be recognised as part of the
    preceding list item rather than as fresh prose — inserting a blank line
    there would sever the item from its own continuation.
    """
    if _RULE_RE.match(line):
        return "rule"
    if _HEADING_RE.match(line):
        return "heading"
    if _LIST_RE.match(line):
        return "list"
    if _QUOTE_RE.match(line):
        return "quote"
    if _TABLE_RE.match(line):
        return "table"
    if in_list and line[:1].isspace():
        return "list"
    return "prose"


def _keep_indent(line: str) -> str:
    """Turn the leading spaces of ``line`` into non-breaking spaces.

    Slack drops leading spaces, and four of them after a blank line would start
    a code block. A tab counts as four spaces.
    """
    body = line.lstrip(" \t")
    indent = line[: len(line) - len(body)].expandtabs(4)
    return NBSP * len(indent) + body


def lay_out_markdown(text: str) -> str:
    """Return ``text`` with the blank lines and indentation Slack needs.

    Args:
        text: Agent-authored Markdown, typically written with single newlines.

    Returns:
        The same content with a blank line where two kinds of block meet,
        leading spaces of plain lines made non-breaking, fenced code preserved
        verbatim, runs of blank lines collapsed to one, and no leading or
        trailing blank lines.
    """
    if not text:
        return text

    out: List[str] = []
    fence = ""
    in_list = False
    prev_kind = ""

    for raw in text.split("\n"):
        line = raw.rstrip()
        after = _next_fence(line, fence)

        if fence and after:
            out.append(raw)  # code: leading whitespace is meaningful
            continue

        if after or fence:  # this line opens or closes a fence
            if after and out and out[-1] != "":
                out.append("")
            out.append(line)
            fence = after
            prev_kind = "fence"
            in_list = False
            continue

        if not line:
            if out and out[-1] != "":
                out.append("")
            # A blank line does not end a list: an indented continuation may
            # still follow it (a "loose" list). prev_kind is kept so the next
            # line is still judged against the construct it belongs to.
            continue

        kind = _classify(line, in_list)

        # Air between constructs, but never inside one.
        if out and out[-1] != "" and not (kind in _TIGHT_KINDS and kind == prev_kind):
            out.append("")

        out.append(_keep_indent(line) if kind == "prose" else line)
        prev_kind = kind
        in_list = kind == "list"

    while out and out[-1] == "":
        out.pop()
    return "\n".join(out)


def split_markdown(text: str, max_size: int) -> List[str]:
    """Split laid-out Markdown into chunks of at most ``max_size`` characters.

    Each chunk is sent as its own message and parsed on its own. Cuts fall on
    line ends. A code fence open at a cut is closed at the end of the chunk and
    opened again, with its original opening line, at the start of the next one.
    A line longer than a chunk is cut inside the line. No chunk starts or ends
    with a blank line.

    Raises:
        ValueError: if ``max_size`` is not positive.
    """
    if max_size < 1:
        raise ValueError(f"max_size must be positive, got {max_size}")
    if len(text) <= max_size:
        return [text]
    splitter = _Splitter(max_size)
    for line in text.split("\n"):
        splitter.add(line)
    return splitter.finish()


class _Splitter:
    """Pack lines into chunks, carrying an open code fence across each cut."""

    def __init__(self, max_size: int):
        self.max_size = max_size
        self.chunks: List[str] = []
        self.current = ""  # the chunk being built
        self.start = ""    # what ``current`` held when the chunk began
        self.fence = ""    # marker of the fence open at the end of ``current``
        self.opener = ""   # the line that opened that fence

    def add(self, line: str) -> None:
        while True:
            if not self.current and not line:
                return  # no chunk starts with a blank line
            after = _next_fence(line, self.fence)
            opener = line if after and not self.fence else self.opener
            candidate = f"{self.current}\n{line}" if self.current else line
            if len(candidate) + self._closing_cost(after, opener) <= self.max_size:
                self.current, self.fence, self.opener = candidate, after, opener
                return
            if self.current == self.start:
                line = self._cut(line)  # the line alone does not fit
            else:
                self._flush()

    def finish(self) -> List[str]:
        if self.current != self.start or not self.chunks:
            self.chunks.append(self.current.rstrip("\n"))
        return self.chunks

    def _closing_cost(self, fence: str, opener: str) -> int:
        """Characters needed to close ``fence`` at a cut; 0 if it is not carried.

        A fence is carried only when reopening and closing it takes at most a
        quarter of a chunk. That bound keeps room for content in every chunk,
        so splitting always makes progress.
        """
        if fence and len(opener) + len(fence) + 2 <= self.max_size // 4:
            return len(fence) + 1
        return 0

    def _flush(self) -> None:
        carry = self._closing_cost(self.fence, self.opener) > 0
        chunk = self.current.rstrip("\n")
        self.chunks.append(f"{chunk}\n{self.fence}" if carry else chunk)
        self.current = self.start = self.opener if carry else ""

    def _cut(self, line: str) -> str:
        """Fill the chunk with the head of ``line``, flush it, return the rest."""
        prefix = f"{self.current}\n" if self.current else ""
        room = self.max_size - len(prefix) - self._closing_cost(self.fence, self.opener)
        self.current = prefix + line[:room]
        self._flush()
        return line[room:]
