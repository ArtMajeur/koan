"""Tests for the outbound Markdown subset → HTML translation (Telegram, Matrix).

Contract: specs/components/bridge.md, "Outbound text is Markdown; each
provider renders it".
"""

import pytest

from app.messaging.markdown_html import html_to_plain, markdown_to_html


class TestNothingToRender:
    """Text without the subset returns None so the caller sends it as plain text."""

    @pytest.mark.parametrize("text", [
        "Mission done, all tests pass.",
        "just plain text with <html> & entities",
        "Renamed __init__.py and __main__ handling",
        "Call run(**kwargs) or f(*args, **opts)",
        "x**2 + y**2 == 2**10",
        "snake_case_name and _private",
        "#hashtag and #123 refs",
        "🏁 [my-toolkit] Mission done",
        "- item one\n- item two\n1. step one",
        "Single ``` fence never closed",
        "[label](javascript:alert(1))",
        "",
    ])
    def test_returns_none(self, text):
        assert markdown_to_html(text) is None


class TestBold:
    def test_paired_markers_become_bold(self):
        assert markdown_to_html("**Done**: merged") == "<b>Done</b>: merged"

    def test_identifiers_beside_bold_survive(self):
        text = "**Fixed** __init__.py and run(**kwargs)"
        assert markdown_to_html(text) == (
            "<b>Fixed</b> __init__.py and run(**kwargs)"
        )

    def test_unpaired_double_star_is_literal(self):
        assert markdown_to_html("**kwargs and **Bold**") == (
            "**kwargs and <b>Bold</b>"
        )

    def test_text_around_bold_is_escaped(self):
        assert markdown_to_html("**a** < b & c") == "<b>a</b> &lt; b &amp; c"

    def test_double_underscore_is_not_bold(self):
        assert markdown_to_html("__init__ and **x**") == "__init__ and <b>x</b>"


class TestLinks:
    def test_markdown_link_becomes_anchor(self):
        text = "See [PR #26](https://github.com/owner/repo/pull/26)."
        assert markdown_to_html(text) == (
            'See <a href="https://github.com/owner/repo/pull/26">PR #26</a>.'
        )

    def test_ampersand_in_url_is_escaped(self):
        text = "[search](https://example.com/?a=1&b=2)"
        assert markdown_to_html(text) == (
            '<a href="https://example.com/?a=1&amp;b=2">search</a>'
        )

    def test_bold_label(self):
        text = "[**PR**](https://example.com/pr/1)"
        assert markdown_to_html(text) == (
            '<a href="https://example.com/pr/1"><b>PR</b></a>'
        )


class TestInlineCode:
    def test_code_span(self):
        assert markdown_to_html("Edit `__init__.py` now") == (
            "Edit <code>__init__.py</code> now"
        )

    def test_markdown_inside_code_is_literal(self):
        assert markdown_to_html("Use `**kwargs` here") == (
            "Use <code>**kwargs</code> here"
        )

    def test_code_content_is_escaped(self):
        assert markdown_to_html("`a<b && c`") == "<code>a&lt;b &amp;&amp; c</code>"


class TestHeadings:
    def test_heading_becomes_bold_line(self):
        assert markdown_to_html("## Summary\nAll good") == "<b>Summary</b>\nAll good"

    def test_bold_inside_heading_is_not_nested(self):
        assert markdown_to_html("### **Summary**") == "<b>Summary</b>"

    def test_closing_hashes_removed(self):
        assert markdown_to_html("# Title ##") == "<b>Title</b>"


class TestLists:
    def test_list_markers_stay_as_text(self):
        text = "- **one**\n* two\n1. `three`"
        assert markdown_to_html(text) == (
            "- <b>one</b>\n* two\n1. <code>three</code>"
        )


class TestFencedCode:
    def test_simple_code_block(self):
        result = markdown_to_html("Header\n\n```\ncode here\n```")
        assert result == "Header\n\n<pre>code here</pre>"

    def test_text_outside_block_is_escaped(self):
        result = markdown_to_html("x < y & z > w\n```\ncode\n```")
        assert result == "x &lt; y &amp; z &gt; w\n<pre>code</pre>"

    def test_code_inside_block_is_escaped(self):
        result = markdown_to_html("header\n```\nif (x < 10) { foo(); }\n```")
        assert "<pre>if (x &lt; 10) { foo(); }</pre>" in result

    def test_language_identifier_stripped(self):
        result = markdown_to_html("header\n```python\nprint('hello')\n```")
        assert "<pre>print(&#x27;hello&#x27;)</pre>" in result
        assert "python" not in result

    def test_markdown_inside_block_is_literal(self):
        result = markdown_to_html("```\ndef run(**kwargs):\n    return **x**\n```")
        assert result == "<pre>def run(**kwargs):\n    return **x**</pre>"

    def test_unpaired_last_fence_stays_literal(self):
        result = markdown_to_html("**a**\n```\nb\n```\nc ``` d")
        assert result == "<b>a</b>\n<pre>b</pre>\nc ``` d"

    def test_multiple_code_blocks(self):
        result = markdown_to_html("intro\n```\nblock1\n```\nmiddle\n```\nblock2\n```")
        assert result == "intro\n<pre>block1</pre>\nmiddle\n<pre>block2</pre>"

    def test_non_alpha_first_line_kept_as_code(self):
        result = markdown_to_html("header\n```\n10:00 — Step 1\n10:05 — Step 2\n```")
        assert "<pre>10:00 — Step 1\n10:05 — Step 2</pre>" in result


class TestRealMessageShapes:
    def test_mission_notification(self):
        text = (
            "🏁 [my-toolkit] Mission done: keep Markdown in the outbox\n"
            "**What changed**\n"
            "- `format_outbox.py` keeps **bold** and lists\n"
            "- Telegram renders [PR #26](https://github.com/owner/repo/pull/26)\n"
            "- `__init__.py` and run(**kwargs) stay intact"
        )
        assert markdown_to_html(text) == (
            "🏁 [my-toolkit] Mission done: keep Markdown in the outbox\n"
            "<b>What changed</b>\n"
            "- <code>format_outbox.py</code> keeps <b>bold</b> and lists\n"
            '- Telegram renders <a href="https://github.com/owner/repo/pull/26">'
            "PR #26</a>\n"
            "- <code>__init__.py</code> and run(**kwargs) stay intact"
        )

    def test_live_skill_format(self):
        text = (
            "# Mission: fix bug\n"
            "Project: koan\n\n"
            "```\n"
            "10:00 — Investigating\n"
            "10:05 — Found root cause\n"
            "```"
        )
        assert markdown_to_html(text) == (
            "<b>Mission: fix bug</b>\n"
            "Project: koan\n\n"
            "<pre>10:00 — Investigating\n10:05 — Found root cause</pre>"
        )


class TestHtmlToPlain:
    def test_tags_removed_and_link_kept_as_text(self):
        html = '<b>Done</b>: see <a href="https://x.example/1">PR #1</a>'
        assert html_to_plain(html) == "Done: see PR #1 (https://x.example/1)"

    def test_link_whose_label_is_the_url(self):
        html = '<a href="https://x.example/1">https://x.example/1</a>'
        assert html_to_plain(html) == "https://x.example/1"

    def test_entities_unescaped(self):
        assert html_to_plain("a &lt; b &amp; c &#x27;d&#x27;") == "a < b & c 'd'"

    def test_code_and_pre_tags_removed(self):
        assert html_to_plain("<code>x</code>\n<pre>y = 1</pre>") == "x\ny = 1"

    def test_round_trip_keeps_identifiers(self):
        text = "**Fixed** `__init__.py` and run(**kwargs), see [docs](https://d.example/a?b=1&c=2)"
        assert html_to_plain(markdown_to_html(text)) == (
            "Fixed __init__.py and run(**kwargs), see docs (https://d.example/a?b=1&c=2)"
        )

    def test_user_typed_tags_come_back_as_text(self):
        assert html_to_plain(markdown_to_html("**x** <b>not a tag</b>")) == (
            "x <b>not a tag</b>"
        )
