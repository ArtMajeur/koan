"""Signing key for dashboard sessions: random, per instance, kept on disk."""
import contextlib
import hashlib
import hmac
import logging
import os
import secrets
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)

_KEY_DIR = ".dashboard"
_KEY_FILE = "session-key"
_KEY_BYTES = 32


def session_key(instance_dir: Path, passphrase: str) -> bytes:
    """Return the key that signs session cookies.

    The secrecy comes from the random instance key, so a cookie no longer lets
    anyone test passphrases offline. The passphrase is mixed in so that changing
    it still signs everybody out.
    """
    return hmac.new(_instance_key(instance_dir), passphrase.encode(), hashlib.sha256).digest()


def _instance_key(instance_dir: Path) -> bytes:
    path = instance_dir / _KEY_DIR / _KEY_FILE
    try:
        return _read(path) or _create(path)
    except OSError as exc:
        logger.warning("Cannot store the dashboard session key (%s): "
                       "sessions will not survive a restart", exc)
        return secrets.token_bytes(_KEY_BYTES)


def _read(path: Path) -> bytes | None:
    """Return the stored key, or None when it is missing or unusable."""
    try:
        key = path.read_bytes()
    except FileNotFoundError:
        return None
    if len(key) == _KEY_BYTES:
        return key
    logger.warning("Dashboard session key is unusable, replacing it")
    path.unlink(missing_ok=True)
    return None


def _create(path: Path) -> bytes:
    """Store a new key and return the one on disk.

    Two dashboard processes can start together: linking a complete temp file
    fails if the other one won, and both then use the same key.
    """
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The agent commits and pushes instance/ with `git add -A`. The directory
    # ignores itself, so the key stays out whatever the instance's .gitignore says.
    (path.parent / ".gitignore").write_text("*\n")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")  # mode 0600
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(_KEY_BYTES))
            f.flush()
            os.fsync(f.fileno())
        with contextlib.suppress(FileExistsError):
            os.link(tmp, path)
    finally:
        os.unlink(tmp)
    return path.read_bytes()
