"""Tests for TelegramProvider — send, poll, chunking, flood protection, configuration."""

from unittest.mock import patch, MagicMock

import pytest
import requests

from app.messaging.telegram import (
    TelegramProvider,
    FLOOD_WINDOW_SECONDS,
    _chunk_html_preserving_tags,
)


@pytest.fixture
def provider():
    """Create a configured TelegramProvider."""
    p = TelegramProvider()
    p._bot_token = "test-token"
    p._chat_id = "12345"
    p._api_base = "https://api.telegram.org/bottest-token"
    return p


class TestConfigure:
    def test_valid_credentials(self, monkeypatch):
        monkeypatch.setenv("KOAN_TELEGRAM_TOKEN", "tok")
        monkeypatch.setenv("KOAN_TELEGRAM_CHAT_ID", "123")
        p = TelegramProvider()
        assert p.configure() is True
        assert p._bot_token == "tok"
        assert p._chat_id == "123"
        assert "tok" in p._api_base

    @patch("app.utils.load_dotenv")
    def test_strips_whitespace_from_chat_id(self, mock_dotenv, monkeypatch):
        monkeypatch.setenv("KOAN_TELEGRAM_TOKEN", "tok")
        monkeypatch.setenv("KOAN_TELEGRAM_CHAT_ID", "-1001234567890\n")
        p = TelegramProvider()
        assert p.configure() is True
        assert p._chat_id == "-1001234567890"

    @patch("app.utils.load_dotenv")
    def test_missing_token(self, mock_dotenv, monkeypatch):
        monkeypatch.delenv("KOAN_TELEGRAM_TOKEN", raising=False)
        monkeypatch.setenv("KOAN_TELEGRAM_CHAT_ID", "123")
        p = TelegramProvider()
        assert p.configure() is False

    @patch("app.utils.load_dotenv")
    def test_missing_chat_id(self, mock_dotenv, monkeypatch):
        monkeypatch.setenv("KOAN_TELEGRAM_TOKEN", "tok")
        monkeypatch.delenv("KOAN_TELEGRAM_CHAT_ID", raising=False)
        p = TelegramProvider()
        assert p.configure() is False


class TestGetters:
    def test_provider_name(self, provider):
        assert provider.get_provider_name() == "telegram"

    def test_channel_id(self, provider):
        assert provider.get_channel_id() == "12345"


class TestSendRaw:
    @patch("app.messaging.telegram.requests.post")
    def test_short_message(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider._send_raw("hello") is True
        mock_post.assert_called_once()
        assert mock_post.call_args[1]["json"]["text"] == "hello"

    @patch("app.messaging.telegram.requests.post")
    def test_long_message_chunked(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider._send_raw("x" * 8500) is True
        assert mock_post.call_count == 3  # 4000 + 4000 + 500

    @patch("app.messaging.telegram.requests.post")
    def test_exact_boundary(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider._send_raw("x" * 4000) is True
        assert mock_post.call_count == 1

    @patch("app.messaging.telegram.requests.post")
    def test_just_over_boundary(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider._send_raw("x" * 4001) is True
        assert mock_post.call_count == 2

    @patch("app.messaging.telegram.requests.post")
    def test_api_error(self, mock_post, provider):
        mock_post.return_value = MagicMock(
            json=lambda: {"ok": False, "description": "bad"},
            text='{"ok":false}',
        )
        assert provider._send_raw("test") is False

    @patch("app.retry.time.sleep")
    @patch("app.messaging.telegram.requests.post",
           side_effect=requests.RequestException("network"))
    def test_network_error(self, mock_post, mock_sleep, provider):
        assert provider._send_raw("test") is False
        # Retried 3 times (2 sleeps)
        assert mock_sleep.call_count == 2

    @patch("app.retry.time.sleep")
    @patch("app.messaging.telegram.requests.post",
           side_effect=ValueError("bad json"))
    def test_json_error(self, mock_post, mock_sleep, provider):
        assert provider._send_raw("test") is False

    @patch("app.retry.time.sleep")
    @patch("app.messaging.telegram.requests.post")
    def test_retry_on_network_then_success(self, mock_post, mock_sleep, provider):
        """_send_raw retries on transient network error and succeeds."""
        mock_post.side_effect = [
            requests.ConnectionError("reset"),
            MagicMock(json=lambda: {"ok": True}),
        ]
        assert provider._send_raw("test") is True
        assert mock_post.call_count == 2
        mock_sleep.assert_called_once_with(1)

    def test_not_configured(self):
        p = TelegramProvider()
        assert p._send_raw("test") is False

    @patch("app.messaging.telegram.requests.post")
    def test_partial_failure_sends_truncation_notice(self, mock_post, provider):
        """If one chunk fails, returns False and sends truncation notice."""
        responses = [
            MagicMock(json=lambda: {"ok": True, "result": {"message_id": 1}}),
            MagicMock(json=lambda: {"ok": False, "description": "limit"}, text="limit"),
            MagicMock(json=lambda: {"ok": True, "result": {"message_id": 2}}),  # notice
        ]
        mock_post.side_effect = responses
        assert provider._send_raw("a" * 5000) is False
        # 2 chunks + 1 truncation notice
        assert mock_post.call_count == 3
        notice_text = mock_post.call_args_list[2][1]["json"]["text"]
        assert "truncated" in notice_text.lower()
        assert "1/2" in notice_text

    @patch("app.messaging.telegram.requests.post")
    def test_all_chunks_fail_no_truncation_notice(self, mock_post, provider):
        """If ALL chunks fail, no truncation notice (nothing was delivered)."""
        mock_post.return_value = MagicMock(
            json=lambda: {"ok": False, "description": "err"}, text="err"
        )
        assert provider._send_raw("a" * 5000) is False
        # Only 2 chunk attempts, no notice (nothing delivered)
        assert mock_post.call_count == 2

    @patch("app.messaging.telegram.requests.post")
    def test_all_chunks_attempted_despite_failure(self, mock_post, provider):
        """All chunks are attempted even when earlier chunks fail."""
        responses = [
            MagicMock(json=lambda: {"ok": False, "description": "err"}, text="err"),
            MagicMock(json=lambda: {"ok": True, "result": {"message_id": 1}}),
            MagicMock(json=lambda: {"ok": True, "result": {"message_id": 2}}),
            MagicMock(json=lambda: {"ok": True, "result": {"message_id": 3}}),  # notice
        ]
        mock_post.side_effect = responses
        # 8500 chars = 3 chunks (4000+4000+500)
        assert provider._send_raw("a" * 8500) is False
        # All 3 chunks attempted + 1 notice (partial delivery: 2/3 sent)
        assert mock_post.call_count == 4
        notice_text = mock_post.call_args_list[3][1]["json"]["text"]
        assert "2/3" in notice_text


class TestChatIdPayloadCoercion:
    """Numeric chat IDs go into the API payload as int (Telegram group-chat fix)."""

    @patch("app.messaging.telegram.requests.post")
    def test_numeric_group_id_sent_as_int(self, mock_post, provider):
        provider._chat_id = "-1001234567890"
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        provider._send_raw("hi")
        assert mock_post.call_args[1]["json"]["chat_id"] == -1001234567890
        assert isinstance(mock_post.call_args[1]["json"]["chat_id"], int)

    @patch("app.messaging.telegram.requests.post")
    def test_non_numeric_id_left_as_string(self, mock_post, provider):
        provider._chat_id = "@my_channel"
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        provider._send_raw("hi")
        assert mock_post.call_args[1]["json"]["chat_id"] == "@my_channel"

    @patch("app.messaging.telegram.requests.post")
    def test_typing_action_coerces_chat_id(self, mock_post, provider):
        provider._chat_id = "-1001234567890"
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        provider.send_typing()
        assert mock_post.call_args[1]["json"]["chat_id"] == -1001234567890

    @patch("app.messaging.telegram.requests.post")
    def test_reaction_coerces_chat_id(self, mock_post, provider):
        provider._chat_id = "-1001234567890"
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        provider.add_reaction(55, "✅")
        assert mock_post.call_args[1]["json"]["chat_id"] == -1001234567890


class TestSendMessage:
    """Tests for send_message with flood protection."""

    @patch("app.messaging.telegram.requests.post")
    def test_first_message_passes(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider.send_message("hello") is True
        mock_post.assert_called_once()

    @patch("app.messaging.telegram.requests.post")
    def test_empty_message(self, mock_post, provider):
        """Empty string goes to _send_raw directly (no flood tracking)."""
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider.send_message("") is True

    @patch("app.messaging.telegram.requests.post")
    @patch("app.messaging.telegram.time.time")
    def test_duplicate_triggers_warning(self, mock_time, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        mock_time.return_value = 1000.0
        provider.send_message("hello")
        mock_time.return_value = 1010.0
        result = provider.send_message("hello")

        assert result is True
        assert mock_post.call_count == 2
        warning = mock_post.call_args_list[1][1]["json"]["text"]
        assert "flood" in warning.lower()

    @patch("app.messaging.telegram.requests.post")
    @patch("app.messaging.telegram.time.time")
    def test_third_duplicate_suppressed(self, mock_time, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        mock_time.return_value = 1000.0
        provider.send_message("hello")
        mock_time.return_value = 1010.0
        provider.send_message("hello")  # warning
        mock_time.return_value = 1020.0
        result = provider.send_message("hello")  # suppressed

        assert result is True
        assert mock_post.call_count == 2  # original + warning only

    @patch("app.messaging.telegram.requests.post")
    @patch("app.messaging.telegram.time.time")
    def test_different_message_resets(self, mock_time, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        mock_time.return_value = 1000.0
        provider.send_message("hello")
        mock_time.return_value = 1010.0
        provider.send_message("hello")  # warning
        mock_time.return_value = 1020.0
        result = provider.send_message("world")

        assert result is True
        assert mock_post.call_count == 3

    @patch("app.messaging.telegram.requests.post")
    @patch("app.messaging.telegram.time.time")
    def test_window_expiry(self, mock_time, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        mock_time.return_value = 1000.0
        provider.send_message("hello")
        mock_time.return_value = 1000.0 + FLOOD_WINDOW_SECONDS + 1
        result = provider.send_message("hello")

        assert result is True
        assert mock_post.call_count == 2
        for call in mock_post.call_args_list:
            assert call[1]["json"]["text"] == "hello"

    @patch("app.messaging.telegram.requests.post")
    @patch("app.messaging.telegram.time.time")
    def test_flood_with_chunks(self, mock_time, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        long_msg = "x" * 5000
        mock_time.return_value = 1000.0
        provider.send_message(long_msg)
        mock_time.return_value = 1010.0
        result = provider.send_message(long_msg)

        assert result is True
        assert mock_post.call_count == 3  # 2 chunks + 1 warning


class TestResetFloodState:
    @patch("app.messaging.telegram.requests.post")
    @patch("app.messaging.telegram.time.time")
    def test_reset_allows_resend(self, mock_time, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        mock_time.return_value = 1000.0
        provider.send_message("hello")
        mock_time.return_value = 1010.0
        provider.send_message("hello")  # warning

        provider.reset_flood_state()

        mock_time.return_value = 1020.0
        result = provider.send_message("hello")
        assert result is True
        assert mock_post.call_count == 3  # original + warning + after reset


class TestPollUpdates:
    @patch("app.messaging.telegram.requests.get")
    def test_returns_updates(self, mock_get, provider):
        mock_get.return_value = MagicMock()
        mock_get.return_value.json.return_value = {
            "ok": True,
            "result": [
                {
                    "update_id": 42,
                    "message": {"text": "hello", "date": 12345,
                                "chat": {"id": 123}},
                }
            ],
        }
        updates = provider.poll_updates()
        assert len(updates) == 1
        assert updates[0].update_id == 42
        assert updates[0].message.text == "hello"
        assert updates[0].message.role == "user"

    @patch("app.messaging.telegram.requests.get")
    def test_passes_offset(self, mock_get, provider):
        mock_get.return_value = MagicMock()
        mock_get.return_value.json.return_value = {"ok": True, "result": []}
        provider.poll_updates(offset=42)
        _, kwargs = mock_get.call_args
        assert kwargs["params"]["offset"] == 42

    @patch("app.messaging.telegram.requests.get")
    def test_no_offset(self, mock_get, provider):
        mock_get.return_value = MagicMock()
        mock_get.return_value.json.return_value = {"ok": True, "result": []}
        provider.poll_updates()
        _, kwargs = mock_get.call_args
        assert "offset" not in kwargs["params"]

    @patch("app.messaging.telegram.requests.get",
           side_effect=requests.RequestException("timeout"))
    def test_network_error(self, mock_get, provider):
        assert provider.poll_updates() == []

    @patch("app.messaging.telegram.requests.get",
           side_effect=requests.RequestException("connection refused"))
    def test_network_error_logs_to_stderr(self, mock_get, provider, capsys):
        """Network errors must be logged to stderr, not silently swallowed."""
        provider.poll_updates()
        captured = capsys.readouterr()
        assert "poll_updates error" in captured.err
        assert "connection refused" in captured.err

    @patch("app.messaging.telegram.requests.get")
    def test_json_error(self, mock_get, provider):
        mock_get.return_value = MagicMock()
        mock_get.return_value.json.side_effect = ValueError("bad")
        assert provider.poll_updates() == []

    @patch("app.messaging.telegram.requests.get")
    def test_json_error_logs_to_stderr(self, mock_get, provider, capsys):
        """JSON parse errors must be logged to stderr, not silently swallowed."""
        mock_get.return_value = MagicMock()
        mock_get.return_value.json.side_effect = ValueError("invalid json")
        provider.poll_updates()
        captured = capsys.readouterr()
        assert "poll_updates error" in captured.err
        assert "invalid json" in captured.err

    @patch("app.messaging.telegram.requests.get")
    def test_update_without_message(self, mock_get, provider):
        mock_get.return_value = MagicMock()
        mock_get.return_value.json.return_value = {
            "ok": True,
            "result": [{"update_id": 10}],
        }
        updates = provider.poll_updates()
        assert len(updates) == 1
        assert updates[0].update_id == 10
        assert updates[0].message is None


class TestSendTyping:
    @patch("app.messaging.telegram.requests.post")
    def test_sends_chat_action(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider.send_typing() is True
        mock_post.assert_called_once()
        call_json = mock_post.call_args[1]["json"]
        assert call_json["action"] == "typing"
        assert call_json["chat_id"] == 12345

    @patch("app.messaging.telegram.requests.post")
    def test_returns_false_on_api_error(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": False})
        assert provider.send_typing() is False

    @patch("app.messaging.telegram.requests.post")
    def test_returns_false_on_network_error(self, mock_post, provider):
        mock_post.side_effect = requests.RequestException("timeout")
        assert provider.send_typing() is False

    def test_returns_false_when_not_configured(self):
        p = TelegramProvider()
        assert p.send_typing() is False


class TestSendWithParseMode:
    """Tests that code blocks trigger HTML parse_mode in API calls."""

    @patch("app.messaging.telegram.requests.post")
    def test_plain_text_no_parse_mode(self, mock_post, provider):
        """Messages without code blocks are sent without parse_mode."""
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        provider._send_raw("plain text message")
        payload = mock_post.call_args[1]["json"]
        assert "parse_mode" not in payload
        assert payload["text"] == "plain text message"

    @patch("app.messaging.telegram.requests.post")
    def test_code_block_sends_html_parse_mode(self, mock_post, provider):
        """Messages with code blocks are converted to HTML and sent with parse_mode."""
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        provider._send_raw("header\n```\ncode\n```")
        payload = mock_post.call_args[1]["json"]
        assert payload["parse_mode"] == "HTML"
        assert "<pre>code</pre>" in payload["text"]
        assert "```" not in payload["text"]

    @patch("app.messaging.telegram.requests.post")
    def test_live_skill_output_rendered(self, mock_post, provider):
        """Full /live output is properly converted for Telegram."""
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        live_output = (
            "# Mission: fix bug\n"
            "Project: koan\n\n"
            "```\n"
            "10:00 — Reading code\n"
            "10:05 — Found issue\n"
            "```"
        )
        provider._send_raw(live_output)
        payload = mock_post.call_args[1]["json"]
        assert payload["parse_mode"] == "HTML"
        assert "<pre>" in payload["text"]
        assert "10:00" in payload["text"]

    @patch("app.messaging.telegram.requests.post")
    def test_bold_list_and_link_rendered_as_html(self, mock_post, provider):
        """A formatter-shaped notification renders bold, code and links."""
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        provider._send_raw(
            "🏁 [my-toolkit] **Merged**\n"
            "- `outbox.py` keeps Markdown\n"
            "- [PR #26](https://github.com/owner/repo/pull/26)"
        )
        payload = mock_post.call_args[1]["json"]
        assert payload["parse_mode"] == "HTML"
        assert payload["text"] == (
            "🏁 [my-toolkit] <b>Merged</b>\n"
            "- <code>outbox.py</code> keeps Markdown\n"
            '- <a href="https://github.com/owner/repo/pull/26">PR #26</a>'
        )

    @patch("app.messaging.telegram.requests.post")
    def test_identifiers_sent_unchanged_as_plain_text(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        text = "Renamed __init__.py; run(**kwargs) and x**2 still work"
        provider._send_raw(text)
        payload = mock_post.call_args[1]["json"]
        assert "parse_mode" not in payload
        assert payload["text"] == text


class TestHtmlRejectedFallback:
    """A chunk Telegram's HTML parser rejects is resent once as plain text."""

    _REJECTED = {
        "ok": False,
        "error_code": 400,
        "description": "Bad Request: can't parse entities: Unexpected end tag at byte offset 9",
    }

    @patch("app.messaging.telegram.requests.post")
    def test_rejected_html_resent_as_plain_text(self, mock_post, provider):
        mock_post.side_effect = [
            MagicMock(json=lambda: self._REJECTED, text="can't parse entities"),
            MagicMock(json=lambda: {"ok": True, "result": {"message_id": 7}}),
        ]
        text = "**Done** — see [PR #26](https://github.com/owner/repo/pull/26)"
        assert provider._send_raw(text) is True
        assert mock_post.call_count == 2
        retry = mock_post.call_args_list[1][1]["json"]
        assert "parse_mode" not in retry
        assert retry["text"] == (
            "Done — see PR #26 (https://github.com/owner/repo/pull/26)"
        )
        assert provider.get_last_message_ids() == [7]

    @patch("app.messaging.telegram.requests.post")
    def test_plain_text_failure_is_not_retried(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: self._REJECTED, text="err")
        assert provider._send_raw("plain text") is False
        assert mock_post.call_count == 1

    @patch("app.messaging.telegram.requests.post")
    def test_plain_retry_failure_returns_false(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: self._REJECTED, text="err")
        assert provider._send_raw("**Done**") is False
        assert mock_post.call_count == 2


class TestAddReaction:
    @patch("app.messaging.telegram.requests.post")
    def test_add_reaction_posts_set_message_reaction(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        assert provider.add_reaction(55, "✅") is True
        args, kwargs = mock_post.call_args
        assert args[0].endswith("/setMessageReaction")
        assert kwargs["json"]["chat_id"] == 12345
        assert kwargs["json"]["message_id"] == 55
        assert kwargs["json"]["reaction"] == [{"type": "emoji", "emoji": "✅"}]

    def test_add_reaction_no_message_id_returns_false(self, provider):
        assert provider.add_reaction(0, "✅") is False

    @patch("app.messaging.telegram.requests.post")
    def test_add_reaction_api_failure_returns_false(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": False})
        assert provider.add_reaction(55, "✅") is False


class TestChunkHtmlPreservingPre:
    """Chunking must never split a <pre>/</pre> pair (regression: /reports crash).

    Production incident 2026-07-12: a long /reports digest was HTML-converted to
    a big <pre> table, then char-sliced at 4000, cutting the block in half. Both
    halves failed Telegram's HTML parser ("can't find end tag corresponding to
    start tag pre" / "unexpected end tag") and the report was silently dropped.
    """

    def _balanced(self, chunk):
        return chunk.count("<pre>") == chunk.count("</pre>")

    def test_small_html_unchanged(self):
        html = "<pre>hi</pre>"
        assert _chunk_html_preserving_tags(html, 4000) == [html]

    def test_large_single_pre_block_split_keeps_tags_balanced(self):
        # One <pre> table far bigger than the limit — the real failure shape.
        inner = "\n".join(f"row-{i:04d} some data here" for i in range(400))
        html = f"<pre>{inner}</pre>"
        assert len(html) > 4000
        chunks = _chunk_html_preserving_tags(html, 4000)
        assert len(chunks) > 1
        for c in chunks:
            assert len(c) <= 4000
            assert self._balanced(c)
            assert c.startswith("<pre>") and c.endswith("</pre>")
        # No data lost: every row survives somewhere across the chunks
        # (a boundary newline may move, but no row content is dropped).
        joined = "".join(c[len("<pre>"):-len("</pre>")] for c in chunks)
        for i in range(400):
            assert f"row-{i:04d} some data here" in joined

    def test_two_pre_blocks_never_split_mid_tag(self):
        # Week + month digest: two blocks joined, total over the limit.
        block = "<pre>" + "\n".join(f"line {i}" for i in range(300)) + "</pre>"
        html = block + "\n\n" + block
        assert len(html) > 4000
        chunks = _chunk_html_preserving_tags(html, 4000)
        for c in chunks:
            assert len(c) <= 4000
            assert self._balanced(c)

    def test_oversized_single_line_hard_split_stays_balanced(self):
        html = "<pre>" + "x" * 9000 + "</pre>"
        chunks = _chunk_html_preserving_tags(html, 4000)
        for c in chunks:
            assert len(c) <= 4000
            assert self._balanced(c)


class TestChunkHtmlPreservingInlineTags:
    """A chunk boundary never splits an inline element that fits in one chunk."""

    @staticmethod
    def _balanced(chunk):
        return (chunk.count("<b>") == chunk.count("</b>")
                and chunk.count("<a ") == chunk.count("</a>")
                and chunk.count("<code>") == chunk.count("</code>"))

    def test_long_list_splits_at_line_breaks(self):
        lines = [
            f'- <b>item {i}</b>: <a href="https://github.com/owner/repo/pull/{i}">PR</a>'
            for i in range(200)
        ]
        html = "\n".join(lines)
        assert len(html) > 4000
        chunks = _chunk_html_preserving_tags(html, 4000)
        assert len(chunks) > 1
        for c in chunks:
            assert len(c) <= 4000
            assert self._balanced(c)
        assert "".join(chunks) == html

    def test_single_oversized_line_never_cuts_an_element(self):
        html = "<b>bold</b> <code>x</code> " * 400
        assert len(html) > 4000
        chunks = _chunk_html_preserving_tags(html, 4000)
        assert len(chunks) > 1
        for c in chunks:
            assert len(c) <= 4000
            assert self._balanced(c)
        assert "".join(chunks) == html


class TestSendRawPreChunking:
    @patch("app.messaging.telegram.requests.post")
    def test_long_report_every_sent_chunk_has_balanced_pre(self, mock_post, provider):
        """Every chunk actually sent to Telegram must have balanced <pre> tags."""
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        table = "\n".join(f"project-{i:03d}   {i:>5} {i:>5} 100% {i:>6} {i:>5}"
                          for i in range(400))
        report = f"PR Report\n```\n{table}\n```"
        assert provider._send_raw(report) is True
        assert mock_post.call_count > 1  # forced to chunk
        for call in mock_post.call_args_list:
            payload = call[1]["json"]
            assert payload.get("parse_mode") == "HTML"
            text = payload["text"]
            assert len(text) <= 4000
            assert text.count("<pre>") == text.count("</pre>")

    @patch("app.messaging.telegram.requests.post")
    def test_long_markdown_digest_every_chunk_has_balanced_tags(self, mock_post, provider):
        mock_post.return_value = MagicMock(json=lambda: {"ok": True})
        digest = "\n".join(
            f"- **my-toolkit#{i}** approved, green: [merge it](https://github.com/owner/repo/pull/{i})"
            for i in range(200)
        )
        assert provider._send_raw(digest) is True
        assert mock_post.call_count > 1
        for call in mock_post.call_args_list:
            payload = call[1]["json"]
            assert payload.get("parse_mode") == "HTML"
            text = payload["text"]
            assert len(text) <= 4000
            assert text.count("<b>") == text.count("</b>")
            assert text.count("<a ") == text.count("</a>")
