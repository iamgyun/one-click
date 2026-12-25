"""Receive local COSMOHACK secrets over stdin and read them for the WSL API.

The CLI accepts only a secret *kind*; the secret itself never appears in argv.
Files live in a WSL-native ~/cosmohack/one-click* copy under var/local-secrets.
"""

from __future__ import annotations

import os
import re
import stat
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SECRET_FILES = {"vnc": "vnc-password", "host-token": "host-agent.token"}
PATTERNS = {
    "vnc": re.compile(rb"[ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789]{8}\Z"),
    "host-token": re.compile(rb"[0-9a-f]{64}\Z"),
}


def validate_native_root(root: Path = ROOT) -> None:
    if os.name != "posix":
        raise ValueError("Run in WSL Ubuntu")
    home = Path.home().resolve()
    expected_roots = {
        home / "cosmohack" / "one-click",
        home / "cosmohack" / "one-click-iamgyun",
    }
    resolved = root.resolve()
    if resolved not in expected_roots or resolved.is_relative_to(Path("/mnt")):
        raise ValueError("Run a WSL-native ~/cosmohack/one-click or one-click-iamgyun copy")


def validate_value(kind: str, value: bytes) -> None:
    if kind not in SECRET_FILES or not PATTERNS[kind].fullmatch(value):
        raise ValueError("Invalid local secret format")


def _private_directory(root: Path, *, create: bool) -> Path:
    variable = root / "var"
    if variable.is_symlink() or not variable.is_dir():
        raise ValueError("WSL var directory is missing or linked")
    directory = variable / "local-secrets"
    if directory.is_symlink():
        raise ValueError("Secret directory is linked")
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    details = directory.stat()
    if not stat.S_ISDIR(details.st_mode) or details.st_uid != os.getuid():
        raise ValueError("Secret directory owner is invalid")
    if stat.S_IMODE(details.st_mode) != 0o700:
        if not create:
            raise ValueError("Secret directory permissions are invalid")
        directory.chmod(0o700)
    if directory.resolve().parent != root.resolve() / "var":
        raise ValueError("Secret directory leaves the WSL repository")
    return directory


def store_secret(root: Path, kind: str, value: bytes) -> None:
    validate_value(kind, value)
    os.umask(0o077)
    directory = _private_directory(root, create=True)
    destination = directory / SECRET_FILES[kind]
    if destination.is_symlink():
        raise ValueError("Secret file is linked")
    if destination.exists():
        details = destination.stat()
        if not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid() or details.st_nlink != 1:
            raise ValueError("Existing secret file is unsafe")

    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{SECRET_FILES[kind]}.", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary_name, 0o600)
        os.replace(temporary_name, destination)
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(temporary_name):
            os.unlink(temporary_name)


def read_secret(root: Path, kind: str) -> str:
    if kind not in SECRET_FILES:
        raise ValueError("Unknown local secret kind")
    directory = _private_directory(root, create=False)
    secret_file = directory / SECRET_FILES[kind]
    if secret_file.is_symlink():
        raise ValueError("Secret file is linked")
    details = secret_file.stat()
    if not stat.S_ISREG(details.st_mode) or details.st_uid != os.getuid() or details.st_nlink != 1:
        raise ValueError("Secret file owner or type is invalid")
    if stat.S_IMODE(details.st_mode) != 0o600:
        raise ValueError("Secret file permissions are invalid")
    value = secret_file.read_bytes()
    validate_value(kind, value)
    return value.decode("ascii")


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] != "receive" or sys.argv[2] not in SECRET_FILES:
        raise SystemExit("Usage: local_secrets.py receive {vnc|host-token}")
    try:
        validate_native_root()
        value = sys.stdin.buffer.read(129)
        if len(value) > 128:
            raise ValueError("Secret input too long")
        store_secret(ROOT, sys.argv[2], value)
    except (OSError, ValueError):
        raise SystemExit("Local secret handoff failed") from None


if __name__ == "__main__":
    main()
