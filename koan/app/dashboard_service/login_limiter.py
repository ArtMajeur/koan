"""Per-client limit on failed dashboard logins (in memory, per process)."""
import ipaddress
import math
import threading
import time
from typing import Callable

MAX_FAILURES = 5
WINDOW_SECONDS = 15 * 60
MAX_CLIENTS = 10_000


def client_key(remote_addr: str | None, real_ip: str | None, behind_railway: bool) -> str:
    """Return the key that failed logins are counted under.

    Railway's edge overwrites ``X-Real-IP``, so the header is trusted there and
    only there: anywhere else the client could send a new value on each try.
    IPv6 clients are grouped by /64, the block a single subscriber controls.
    """
    candidates = (real_ip, remote_addr) if behind_railway else (remote_addr,)
    for raw in candidates:
        try:
            address = ipaddress.ip_address((raw or "").strip())
        except ValueError:
            continue
        if address.version == 6:
            if address.ipv4_mapped:
                return str(address.ipv4_mapped)
            return str(ipaddress.ip_network((int(address), 64), strict=False))
        return str(address)
    return "unknown"


class LoginLimiter:
    """Sliding window over the failed logins of each client."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def begin_attempt(self, client: str) -> int:
        """Reserve an attempt. Return 0 if allowed, else the seconds to wait.

        The attempt counts as failed until :meth:`clear` is called, so parallel
        requests cannot all pass the check before the first failure is recorded.
        """
        with self._lock:
            now = self._clock()
            recent = [t for t in self._failures.get(client, []) if now - t < WINDOW_SECONDS]
            if len(recent) >= MAX_FAILURES:
                return max(1, math.ceil(recent[0] + WINDOW_SECONDS - now))
            # Re-insert last, so that the first key is the least recently active.
            self._failures.pop(client, None)
            self._failures[client] = [*recent, now]
            if len(self._failures) > MAX_CLIENTS:
                del self._failures[next(iter(self._failures))]
            return 0

    def clear(self, client: str) -> None:
        """Forget the failures of a client that logged in."""
        with self._lock:
            self._failures.pop(client, None)
