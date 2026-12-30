"""Tests for the dashboard login limit and session key."""
import subprocess
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest
from flask import Flask

from app import dashboard
from app.dashboard._helpers import configure_security
from app.dashboard_service import login_limiter
from app.dashboard_service.login_limiter import (
    MAX_FAILURES,
    WINDOW_SECONDS,
    LoginLimiter,
    client_key,
)
from app.dashboard_service.session_key import session_key


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def client(clock, monkeypatch):
    monkeypatch.delenv("KOAN_DEPLOY", raising=False)
    with patch.object(dashboard.state, "DASHBOARD_PWD", "s3cret"), \
         patch.object(dashboard.state, "LOGIN_LIMITER", LoginLimiter(clock)):
        yield dashboard.app.test_client()


def _login(client, passphrase, addr="203.0.113.1", **headers):
    return client.post("/login", data={"passphrase": passphrase}, headers=headers,
                       environ_overrides={"REMOTE_ADDR": addr})


def _exhaust(client, **kwargs):
    for _ in range(MAX_FAILURES):
        assert _login(client, "nope", **kwargs).status_code == 200


class TestLoginLimit:
    def test_blocks_after_max_failures_even_with_right_passphrase(self, client):
        _exhaust(client)
        resp = _login(client, "s3cret")
        assert resp.status_code == 429
        assert resp.headers["Retry-After"] == str(WINDOW_SECONDS)
        assert b"Try again in 15 min" in resp.data
        assert client.get("/api/status").status_code == 401

    def test_unblocks_after_the_window(self, client, clock):
        _exhaust(client)
        clock.now += WINDOW_SECONDS
        assert _login(client, "s3cret").status_code == 302

    def test_other_address_is_not_blocked(self, client):
        _exhaust(client)
        assert _login(client, "s3cret", addr="203.0.113.2").status_code == 302

    def test_success_resets_the_count(self, client):
        for _ in range(MAX_FAILURES - 1):
            _login(client, "nope")
        assert _login(client, "s3cret").status_code == 302
        _exhaust(client)

    def test_open_session_survives_a_block(self, client):
        _login(client, "s3cret")
        other = dashboard.app.test_client()
        _exhaust(other)
        assert _login(other, "s3cret").status_code == 429
        assert client.get("/api/provider").status_code == 200

    def test_non_ascii_passphrase_is_a_plain_failure(self, client):
        assert _login(client, "é").status_code == 200

    def test_forged_header_does_not_bypass_the_limit(self, client):
        for i in range(MAX_FAILURES):
            _login(client, "nope", **{"X-Real-IP": f"198.51.100.{i}"})
        resp = _login(client, "nope", **{"X-Real-IP": "198.51.100.99"})
        assert resp.status_code == 429

    def test_railway_counts_by_real_ip(self, client, monkeypatch):
        monkeypatch.setenv("KOAN_DEPLOY", "railway")
        _exhaust(client, **{"X-Real-IP": "198.51.100.1"})
        assert _login(client, "s3cret", **{"X-Real-IP": "198.51.100.1"}).status_code == 429
        assert _login(client, "s3cret", **{"X-Real-IP": "198.51.100.2"}).status_code == 302

    def test_parallel_attempts_cannot_exceed_the_limit(self, clock):
        limiter = LoginLimiter(clock)
        with ThreadPoolExecutor(20) as pool:
            waits = list(pool.map(lambda _: limiter.begin_attempt("a"), range(100)))
        assert waits.count(0) == MAX_FAILURES

    def test_memory_is_bounded(self, clock, monkeypatch):
        monkeypatch.setattr(login_limiter, "MAX_CLIENTS", 3)
        limiter = LoginLimiter(clock)
        for i in range(10):
            limiter.begin_attempt(str(i))
        assert len(limiter._failures) == 3


@pytest.mark.parametrize("remote, real_ip, railway, expected", [
    ("10.0.0.1", "198.51.100.1", False, "10.0.0.1"),
    ("10.0.0.1", "198.51.100.1", True, "198.51.100.1"),
    ("10.0.0.1", None, True, "10.0.0.1"),
    ("10.0.0.1", "garbage", True, "10.0.0.1"),
    ("2001:db8:1:2:3::4", None, False, "2001:db8:1:2::/64"),
    ("::ffff:203.0.113.1", None, False, "203.0.113.1"),
    (None, None, False, "unknown"),
])
def test_client_key(remote, real_ip, railway, expected):
    assert client_key(remote, real_ip, railway) == expected


class TestSessionKey:
    def test_stable_across_restarts(self, tmp_path):
        assert session_key(tmp_path, "pw") == session_key(tmp_path, "pw")

    def test_differs_between_instances_with_the_same_passphrase(self, tmp_path):
        assert session_key(tmp_path / "a", "pw") != session_key(tmp_path / "b", "pw")

    def test_changing_the_passphrase_changes_the_key(self, tmp_path):
        assert session_key(tmp_path, "pw") != session_key(tmp_path, "other")

    def test_file_is_private_and_not_committed(self, tmp_path):
        session_key(tmp_path, "pw")
        assert (tmp_path / ".dashboard" / "session-key").stat().st_mode & 0o777 == 0o600
        subprocess.run(["git", "init", "-q", tmp_path], check=True)
        subprocess.run(["git", "-C", tmp_path, "add", "-A"], check=True)
        staged = subprocess.run(["git", "-C", tmp_path, "diff", "--cached", "--name-only"],
                                check=True, capture_output=True, text=True).stdout
        assert staged == ""

    def test_processes_starting_together_share_the_key(self, tmp_path):
        with ThreadPoolExecutor(8) as pool:
            keys = set(pool.map(lambda _: session_key(tmp_path, "pw"), range(8)))
        assert len(keys) == 1

    def test_unusable_file_is_replaced(self, tmp_path):
        session_key(tmp_path, "pw")
        path = tmp_path / ".dashboard" / "session-key"
        path.write_bytes(b"")
        key = session_key(tmp_path, "pw")
        assert len(path.read_bytes()) == 32
        assert session_key(tmp_path, "pw") == key

    def test_unwritable_instance_still_starts(self, tmp_path):
        blocker = tmp_path / "file"
        blocker.write_text("")
        assert len(session_key(blocker, "pw")) == 32

    def test_cookie_survives_an_app_restart(self, tmp_path):
        def signer():
            app = Flask(__name__)
            configure_security(app)
            return app.session_interface.get_signing_serializer(app)

        with patch.object(dashboard.state, "INSTANCE_DIR", tmp_path), \
             patch.object(dashboard.state, "DASHBOARD_PWD", "pw"):
            cookie = signer().dumps({"koan_dashboard_authed": True})
            assert signer().loads(cookie) == {"koan_dashboard_authed": True}
