"""Local operator credentials and short-lived, in-memory browser sessions."""

from __future__ import annotations

import base64
from collections import deque
from dataclasses import dataclass
import hashlib
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time


PBKDF2_ITERATIONS = 600_000
SESSION_TTL = 600
MAX_SESSIONS = 8
MAX_PASSWORD_BYTES = 256
MIN_PASSWORD_BYTES = 8
MAX_INITIAL_PASSWORD_FILE_BYTES = 1024
ATTEMPT_WINDOW = 60
MAX_IP_ATTEMPTS = 5
MAX_GLOBAL_ATTEMPTS = 30
MAX_CONFIG_BYTES = 4096
ACCESS_CONFIG_NAME = "operator-access.json"
MAX_OPERATOR_IPS = 5
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_COOKIE_NAME = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+\Z")
_COOKIE_VALUE = re.compile(r"[\x21\x23-\x2b\x2d-\x3a\x3c-\x5b\x5d-\x7e]*\Z")
_CONFIG_ERROR = "운영자 인증 설정을 읽거나 준비할 수 없습니다."


class AuthConfigurationError(RuntimeError):
    """A fixed-message failure that never contains credential/configuration data."""


@dataclass(frozen=True, repr=False)
class Credentials:
    salt: bytes
    password_hash: bytes
    iterations: int = PBKDF2_ITERATIONS


def _password_bytes(password: str) -> bytes | None:
    if not isinstance(password, str) or len(password) > MAX_PASSWORD_BYTES:
        return None
    try:
        encoded = password.encode("utf-8")
    except UnicodeEncodeError:
        return None
    return encoded if 0 < len(encoded) <= MAX_PASSWORD_BYTES else None


def _validate_credentials(credentials: Credentials) -> None:
    if (
        not isinstance(credentials, Credentials)
        or type(credentials.salt) is not bytes
        or len(credentials.salt) != 32
        or type(credentials.password_hash) is not bytes
        or len(credentials.password_hash) != 32
        or type(credentials.iterations) is not int
        or credentials.iterations != PBKDF2_ITERATIONS
    ):
        raise AuthConfigurationError(_CONFIG_ERROR)


def credentials_from_password(password: str, *, salt: bytes | None = None) -> Credentials:
    encoded = _password_bytes(password)
    if encoded is None or len(encoded) < MIN_PASSWORD_BYTES:
        raise ValueError("운영자 비밀번호 형식이 올바르지 않습니다.")
    selected_salt = secrets.token_bytes(32) if salt is None else salt
    if type(selected_salt) is not bytes or len(selected_salt) != 32:
        raise ValueError("인증 설정 형식이 올바르지 않습니다.")
    return Credentials(
        selected_salt,
        hashlib.pbkdf2_hmac("sha256", encoded, selected_salt, PBKDF2_ITERATIONS, dklen=32),
    )


def credentials_to_dict(credentials: Credentials) -> dict:
    """Serialize a verifier for local auth.json; never includes the password."""
    _validate_credentials(credentials)
    return {
        "version": 1,
        "algorithm": "pbkdf2_sha256",
        "iterations": PBKDF2_ITERATIONS,
        "salt": base64.b64encode(credentials.salt).decode("ascii"),
        "password_hash": base64.b64encode(credentials.password_hash).decode("ascii"),
    }


def _token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def _operator_addresses(allowed_ips) -> frozenset[str]:
    """Keep every admitted address's five attempts within the global budget."""
    if not isinstance(allowed_ips, (list, tuple)) or len(allowed_ips) > MAX_OPERATOR_IPS:
        raise ValueError("운영자 접속 IP 설정을 확인하세요.")
    addresses = {"127.0.0.1"}
    for value in allowed_ips:
        if not isinstance(value, str):
            raise ValueError("운영자 접속 IP 설정을 확인하세요.")
        address = ipaddress.IPv4Address(value)
        if (address.is_unspecified or address.is_multicast or str(address) == "255.255.255.255"
                or str(address) in addresses):
            raise ValueError("운영자 접속 IP 설정을 확인하세요.")
        addresses.add(str(address))
    # No admitted peer can spend the attempts reserved by another IP's quota.
    if len(addresses) * MAX_IP_ATTEMPTS > MAX_GLOBAL_ATTEMPTS:
        raise ValueError("운영자 접속 IP 수와 로그인 제한을 확인하세요.")
    return frozenset(addresses)


def _cookie_token(cookie_headers: list[str]) -> str | None:
    if not isinstance(cookie_headers, (list, tuple)) or len(cookie_headers) != 1:
        return None
    header = cookie_headers[0]
    if not isinstance(header, str) or len(header) > 4096 or not header.isascii():
        return None
    if any(character in header for character in "\r\n\x00"):
        return None
    seen = set()
    selected = None
    for part in header.split(";"):
        name, separator, value = part.strip(" \t").partition("=")
        if not separator or not _COOKIE_NAME.fullmatch(name) or name in seen:
            return None
        seen.add(name)
        if name == "HM_SESSION":
            if not _TOKEN.fullmatch(value):
                return None
            selected = value
        else:
            unquoted = value[1:-1] if len(value) >= 2 and value[0] == value[-1] == '"' else value
            if not _COOKIE_VALUE.fullmatch(unquoted):
                return None
    return selected


class AuthManager:
    cookie_name = "HM_SESSION"

    def __init__(
        self,
        credentials: Credentials,
        *,
        clock=time.monotonic,
        session_ttl: int = SESSION_TTL,
        initial_password_path: Path | None = None,
        allowed_ips: tuple[str, ...] | list[str] = (),
    ):
        _validate_credentials(credentials)
        if type(session_ttl) is not int or not 1 <= session_ttl <= 86400:
            raise ValueError("세션 유효 시간이 올바르지 않습니다.")
        self.session_ttl = session_ttl
        self._credentials = credentials
        self._clock = clock
        self._initial_password_path = initial_password_path
        self._allowed_ips = _operator_addresses(allowed_ips)
        self._lock = threading.Lock()
        self._sessions: dict[bytes, float] = {}
        self._global_attempts: deque[float] = deque()
        self._attempts_by_ip: dict[str, deque[float]] = {}

    def _prune_locked(self, now: float) -> None:
        for token_hash, expires in list(self._sessions.items()):
            if expires <= now:
                del self._sessions[token_hash]
        cutoff = now - ATTEMPT_WINDOW
        while self._global_attempts and self._global_attempts[0] <= cutoff:
            self._global_attempts.popleft()
        for address, attempts in list(self._attempts_by_ip.items()):
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if not attempts:
                del self._attempts_by_ip[address]

    def allows_client(self, client_ip: str) -> bool:
        try:
            if not isinstance(client_ip, str):
                return False
            return str(ipaddress.IPv4Address(client_ip)) in self._allowed_ips
        except (ValueError, TypeError):
            return False

    def login(self, password: str, client_ip: str) -> tuple[int, str | None]:
        # The socket peer, never a forwarded header, must be admitted before
        # allocating limiter state or performing password verification.
        if not self.allows_client(client_ip):
            return 403, None
        address = str(ipaddress.IPv4Address(client_ip))
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            attempts = self._attempts_by_ip.get(address)
            if len(self._global_attempts) >= MAX_GLOBAL_ATTEMPTS or (
                attempts is not None and len(attempts) >= MAX_IP_ATTEMPTS
            ):
                return 429, None
            self._global_attempts.append(now)
            self._attempts_by_ip.setdefault(address, deque()).append(now)

        encoded = _password_bytes(password)
        if encoded is None:
            return 401, None
        derived = hashlib.pbkdf2_hmac(
            "sha256", encoded, self._credentials.salt, self._credentials.iterations, dklen=32
        )
        if not hmac.compare_digest(derived, self._credentials.password_hash):
            return 401, None

        token = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            while _token_hash(token) in self._sessions:
                token = secrets.token_urlsafe(32)
            if len(self._sessions) >= MAX_SESSIONS:
                del self._sessions[next(iter(self._sessions))]
            self._sessions[_token_hash(token)] = now + self.session_ttl
        if self._initial_password_path is not None:
            try:
                self._initial_password_path.unlink(missing_ok=True)
            except OSError:
                pass
        return 200, token

    def remaining_seconds(self, cookie_headers: list[str]) -> int:
        token = _cookie_token(cookie_headers)
        if token is None:
            return 0
        with self._lock:
            now = self._clock()
            self._prune_locked(now)
            deadline = self._sessions.get(_token_hash(token))
            return 0 if deadline is None else max(1, math.ceil(deadline - now))

    def verify_cookie(self, cookie_headers: list[str]) -> bool:
        return self.remaining_seconds(cookie_headers) > 0

    def logout(self, cookie_headers: list[str]) -> None:
        token = _cookie_token(cookie_headers)
        if token is not None:
            with self._lock:
                self._sessions.pop(_token_hash(token), None)

    def cookie_header(self, token: str, secure: bool) -> str:
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("세션 형식이 올바르지 않습니다.")
        return self._cookie_header(token, self.session_ttl, secure)

    def expired_cookie_header(self, secure: bool) -> str:
        return self._cookie_header("", 0, secure)

    def _cookie_header(self, value: str, max_age: int, secure: bool) -> str:
        result = (
            f"{self.cookie_name}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={max_age}"
        )
        return result + "; Secure" if secure else result


def default_auth_directory() -> Path:
    local_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_data) if local_data else Path.home() / "AppData" / "Local"
    return base / "HackerMonitor"


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _read_credentials(path: Path) -> Credentials:
    if path.is_symlink():
        raise ValueError()
    with path.open("rb") as stream:
        raw = stream.read(MAX_CONFIG_BYTES + 1)
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError()
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(data, dict) or set(data) != {
        "version", "algorithm", "iterations", "salt", "password_hash"
    }:
        raise ValueError()
    if type(data["version"]) is not int or data["version"] != 1 or data["algorithm"] != "pbkdf2_sha256":
        raise ValueError()
    if not isinstance(data["salt"], str) or not isinstance(data["password_hash"], str):
        raise ValueError()
    credentials = Credentials(
        base64.b64decode(data["salt"], validate=True),
        base64.b64decode(data["password_hash"], validate=True),
        data["iterations"],
    )
    _validate_credentials(credentials)
    return credentials


def _read_operator_addresses(directory: Path) -> list[str]:
    path = directory / ACCESS_CONFIG_NAME
    if path.is_symlink():
        raise ValueError()
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_CONFIG_BYTES + 1)
    except FileNotFoundError:
        return []
    if len(raw) > MAX_CONFIG_BYTES:
        raise ValueError()
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    if (not isinstance(data, dict) or set(data) != {"version", "allowed_ips"}
            or type(data["version"]) is not int or data["version"] != 1
            or not isinstance(data["allowed_ips"], list)):
        raise ValueError()
    _operator_addresses(data["allowed_ips"])
    return data["allowed_ips"]


def _write_new_file(path: Path, content: bytes) -> None:
    """Publish complete files without overwriting an existing destination."""
    descriptor, temporary_name = tempfile.mkstemp(prefix=".auth-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _read_initial_password(path: Path) -> str:
    if path.is_symlink():
        raise ValueError()
    with path.open("rb") as stream:
        raw = stream.read(MAX_INITIAL_PASSWORD_FILE_BYTES)
    if len(raw) == MAX_INITIAL_PASSWORD_FILE_BYTES:
        raise ValueError()
    password = raw.decode("utf-8-sig").rstrip("\r\n")
    encoded = _password_bytes(password)
    if encoded is None or len(encoded) < MIN_PASSWORD_BYTES:
        raise ValueError()
    return password


def _bootstrap(directory: Path) -> Credentials:
    lock_path = directory / ".auth-bootstrap.lock"
    descriptor = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descriptor)
    initial_path = directory / "initial-password.txt"
    try:
        auth_path = directory / "auth.json"
        try:
            return _read_credentials(auth_path)
        except FileNotFoundError:
            pass
        password = _read_initial_password(initial_path)
        credentials = credentials_from_password(password)
        data = credentials_to_dict(credentials)
        _write_new_file(auth_path, (json.dumps(data) + "\n").encode("utf-8"))
        return credentials
    finally:
        lock_path.unlink(missing_ok=True)


def load_auth(directory: Path | None = None) -> AuthManager:
    try:
        selected = default_auth_directory() if directory is None else Path(directory)
        selected.mkdir(mode=0o700, parents=True, exist_ok=True)
        allowed_ips = _read_operator_addresses(selected)
        try:
            credentials = _read_credentials(selected / "auth.json")
        except FileNotFoundError:
            credentials = _bootstrap(selected)
        return AuthManager(credentials, initial_password_path=selected / "initial-password.txt",
                           allowed_ips=allowed_ips)
    except (OSError, ValueError, TypeError, RecursionError, AuthConfigurationError):
        raise AuthConfigurationError(_CONFIG_ERROR) from None
