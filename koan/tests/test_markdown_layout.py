"""Tests for the layout and splitting of Slack-bound Markdown."""

import pytest

from app.messaging.markdown_layout import lay_out_markdown, split_markdown

NBSP = "\u00a0"


def test_consecutive_prose_lines_stay_tight():
    """Slack keeps a single newline as a line break (live test, 2026-12-03).

    A blank line between two prose lines would only add a gap.
    """
    src = "First sentence.\nSecond sentence."
    assert lay_out_markdown(src) == src


def test_list_runs_stay_tight():
    """Markdown already breaks list items; spacing them out would read worse."""
    out = lay_out_markdown("- one\n- two\n- three")
    assert out == "- one\n- two\n- three"


def test_blank_line_inserted_between_prose_and_list():
    """Also a correctness fix: a list glued to a paragraph may not render."""
    out = lay_out_markdown("ACT TODAY\n- merge #463")
    assert out == "ACT TODAY\n\n- merge #463"


def test_prose_after_list_is_separated():
    """Without the blank line, the prose line would join the last list item."""
    out = lay_out_markdown("- one\n- two\nNo review requested of you.")
    assert out == "- one\n- two\n\nNo review requested of you."


def test_heading_gets_air_on_both_sides():
    out = lay_out_markdown("intro\n## Section\nbody")
    assert out == "intro\n\n## Section\n\nbody"


def test_numbered_lists_stay_tight():
    out = lay_out_markdown("1. first\n2. second")
    assert out == "1. first\n2. second"


def test_table_rows_stay_tight():
    src = "| a | b |\n|---|---|\n| 1 | 2 |"
    assert lay_out_markdown(src) == src


def test_blockquote_lines_stay_tight():
    src = "> quoted one\n> quoted two"
    assert lay_out_markdown(src) == src


def test_indented_list_continuation_is_not_severed():
    """An indented continuation belongs to its item, not to a new paragraph."""
    src = "- item one\n  continued here\n- item two"
    assert lay_out_markdown(src) == src


def test_fenced_code_is_preserved_verbatim():
    """Indentation and internal blank lines inside a fence are significant."""
    src = "before\n```python\ndef f():\n\n    return 1\n```\nafter"
    out = lay_out_markdown(src)
    assert "```python\ndef f():\n\n    return 1\n```" in out
    assert out.startswith("before\n\n```")
    assert out.endswith("```\n\nafter")


def test_tilde_fences_are_honoured():
    src = "~~~\n  indented\n~~~"
    assert "  indented" in lay_out_markdown(src)


def test_runs_of_blank_lines_collapse_to_one():
    out = lay_out_markdown("a\n\n\n\nb")
    assert out == "a\n\nb"


def test_leading_and_trailing_blanks_are_stripped():
    assert lay_out_markdown("\n\nbody\n\n\n") == "body"


def test_trailing_whitespace_per_line_is_stripped():
    assert lay_out_markdown("a   \nb\t") == "a\nb"


def test_transform_is_idempotent():
    src = "## Report\n\nOne finding.\n\n- alpha\n- beta\n\nDone."
    assert lay_out_markdown(lay_out_markdown(src)) == lay_out_markdown(src)


def test_single_line_is_untouched():
    """Lifecycle one-liners are the common case and must not gain padding."""
    assert lay_out_markdown("✅ Active — ready to work") == "✅ Active — ready to work"


def test_empty_and_whitespace_only_input():
    assert lay_out_markdown("") == ""
    assert lay_out_markdown("\n\n") == ""


def test_horizontal_rule_gets_air():
    out = lay_out_markdown("above\n---\nbelow")
    assert out == "above\n\n---\n\nbelow"


def test_real_digest_shape_becomes_readable():
    """The shape Kōan actually produced on 2026-08-14."""
    src = (
        "ACT TODAY\n"
        "- marketplace#463 — approved, CLEAN, green: merge it.\n"
        "- marketplace#408 — approved, CLEAN, green since Jul 28.\n"
        "\n"
        "WAITING ON ME\n"
        "- marketplace#408 — 17d\n"
        "No review requested of you. No red CI anywhere."
    )
    out = lay_out_markdown(src)
    assert "ACT TODAY\n\n- marketplace#463" in out
    assert "WAITING ON ME\n\n- marketplace#408" in out
    assert "— 17d\n\nNo review requested" in out
    # list runs themselves stay tight
    assert "merge it.\n- marketplace#408" in out


def test_prose_after_quote_is_separated():
    """Without the blank line, the prose line would join the quote."""
    assert lay_out_markdown("> note\nafter") == "> note\n\nafter"


def test_prose_after_table_is_separated():
    """Without the blank line, the prose line would become a table row."""
    src = "| a |\n|---|\n| 1 |\nafter"
    assert lay_out_markdown(src) == "| a |\n|---|\n| 1 |\n\nafter"


def test_status_tree_keeps_its_lines_and_indentation():
    """Slack drops leading spaces, so /status would lose its tree shape.

    Non-breaking spaces survive (live test, 2026-12-03).
    """
    src = "◎ Missions\n  koan\n    ▶ In progress: 1\n      fix the login bug"
    assert lay_out_markdown(src) == (
        f"◎ Missions\n{NBSP * 2}koan\n{NBSP * 4}▶ In progress: 1\n"
        f"{NBSP * 6}fix the login bug"
    )


def test_four_space_indent_after_blank_line_does_not_become_code():
    """Four leading spaces after a blank line would start a code block."""
    assert lay_out_markdown("a\n\n    b") == f"a\n\n{NBSP * 4}b"


def test_leading_tab_counts_as_four_spaces():
    assert lay_out_markdown("a\n\tb") == f"a\n{NBSP * 4}b"


def test_nested_list_indentation_is_kept():
    """List nesting depends on the leading spaces, so they stay spaces."""
    src = "- parent\n  - child"
    assert lay_out_markdown(src) == src


def test_fence_marker_inside_a_longer_fence_is_code():
    """A shorter or different fence inside a code block does not close it."""
    src = "````\n```\n  inner\n````\nafter"
    assert lay_out_markdown(src) == "````\n```\n  inner\n````\n\nafter"


def test_layout_with_indentation_is_idempotent():
    src = "◎ Missions\n  koan\n- a\n  b\n> q\nend"
    once = lay_out_markdown(src)
    assert lay_out_markdown(once) == once


# split_markdown: one chunk per Slack message, each parsed on its own.


def test_short_text_is_one_chunk():
    assert split_markdown("hello", 10) == ["hello"]


def test_split_falls_on_line_ends():
    lines = [f"line {i:03d}" for i in range(100)]
    text = "\n".join(lines)
    chunks = split_markdown(text, 100)
    assert len(chunks) > 1
    assert all(len(c) <= 100 for c in chunks)
    assert all(set(c.split("\n")) <= set(lines) for c in chunks)
    assert "\n".join(chunks) == text


def test_code_fence_is_closed_and_reopened_across_chunks():
    """A split fence breaks rendering in Slack (live test, 2026-12-03)."""
    text = "Intro.\n\n```python\n" + "x = 1\n" * 50 + "```\n\nOutro."
    chunks = split_markdown(text, 100)
    assert len(chunks) > 2
    assert all(len(c) <= 100 for c in chunks)
    for chunk in chunks:
        fences = [ln for ln in chunk.split("\n") if ln.startswith("```")]
        assert len(fences) % 2 == 0, chunk
    assert all(c.startswith("```python\n") for c in chunks[1:-1])
    assert chunks[-1].endswith("```\n\nOutro.")
    assert sum(c.count("x = 1") for c in chunks) == 50


def test_tilde_and_longer_fences_close_with_their_own_marker():
    text = "~~~~\n" + "z\n" * 80 + "~~~~"
    chunks = split_markdown(text, 60)
    assert len(chunks) > 1
    assert all(c.startswith("~~~~\n") and c.endswith("\n~~~~") for c in chunks)


def test_blank_lines_at_a_split_are_dropped():
    text = "a" * 60 + "\n\n" + "b" * 60
    assert split_markdown(text, 100) == ["a" * 60, "b" * 60]


def test_line_longer_than_a_chunk_is_cut_inside_the_line():
    text = "x" * 250
    chunks = split_markdown(text, 100)
    assert all(len(c) <= 100 for c in chunks)
    assert "".join(chunks) == text


def test_long_line_inside_a_fence_is_cut_and_stays_fenced():
    text = "```\n" + "y" * 250 + "\n```"
    chunks = split_markdown(text, 100)
    assert len(chunks) > 2
    assert all(len(c) <= 100 for c in chunks)
    assert all(c.startswith("```\n") and c.endswith("\n```") for c in chunks)
    body = "".join(c[len("```\n"):-len("\n```")] for c in chunks)
    assert body == "y" * 250


def test_split_rejects_a_non_positive_size():
    with pytest.raises(ValueError):
        split_markdown("text", 0)
