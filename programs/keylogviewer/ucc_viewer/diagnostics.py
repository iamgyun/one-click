"""Read a bounded diagnostic-log tail and expose fixed, non-sensitive summaries."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import re


MAX_TAIL_BYTES = 256 * 1024
_LINE = re.compile(
    r"^(?P<time>[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2},[0-9]{3}) "
    r"(?P<level>DEBUG|INFO|WARNING|ERROR|CRITICAL) (?P<message>.*)$"
)
_START = "전역 키보드 입력 기록 시작"
_EXIT = re.compile(r"프로그램 종료 코드: (-?[0-9]+)")
_REPEATED_FAILURE = re.compile(r"입력 기록 중지: DB 저장 [0-9]+회 연속 실패")
_NO_ERRORS = (
    "확인 가능한 로그에 경고나 오류가 없습니다. 실제 실행 상태는 확인되지 않았습니다."
)
_UNAVAILABLE = "키로거 진단 로그를 확인할 수 없습니다. 실제 실행 상태는 확인되지 않았습니다."


def default_log_path() -> Path:
    local_data = os.environ.get("LOCALAPPDATA")
    base = Path(local_data) if local_data else Path.home() / "AppData" / "Local"
    return base / "OneClickKeylogger" / "keylogger.log"


def _status(state: str, code: str, message: str, time: str | None = None) -> dict:
    return {"state": state, "code": code, "message": message, "time": time}


def _read_tail(path: Path) -> bytes:
    """Read no more than the byte limit, dropping incomplete boundary lines."""
    with path.open("rb") as stream:
        stream.seek(0, os.SEEK_END)
        size = stream.tell()
        start = max(0, size - MAX_TAIL_BYTES)
        stream.seek(start)
        data = stream.read(min(size, MAX_TAIL_BYTES))
    if start:
        # The first byte may be inside a line or UTF-8 character. Do not guess.
        first_newline = data.find(b"\n")
        data = b"" if first_newline < 0 else data[first_newline + 1:]
    last_newline = data.rfind(b"\n")
    return b"" if last_newline < 0 else data[:last_newline + 1]


def _records(data: bytes) -> list[tuple[str, str, str]]:
    records = []
    for raw in data.split(b"\n"):
        try:
            line = raw.removesuffix(b"\r").decode("utf-8")
        except UnicodeDecodeError:
            continue
        match = _LINE.fullmatch(line)
        if match is None:
            continue
        stamp = match["time"]
        try:
            datetime.strptime(stamp, "%Y-%m-%d %H:%M:%S,%f")
        except ValueError:
            continue
        records.append((stamp, match["level"], match["message"]))
    return records


def _error_summary(stamp: str, level: str, message: str) -> dict:
    state = "warning" if level == "WARNING" else "error"
    if message.startswith("DB 저장 실패:"):
        code = "DB_SAVE_FAILED"
        summary = "DB 저장에 실패한 기록이 있습니다. DB 잠금 상태와 저장 권한을 확인하세요."
    elif message.startswith("종료 시 저장 실패:"):
        code = "FINAL_SAVE_FAILED"
        summary = "종료 직전 일부 입력을 DB에 저장하지 못한 기록이 있습니다."
    elif message in {
        "입력 기록 중지: 미저장 입력 보관 한도 초과",
        "입력 기록 중지: 미저장 입력 큐 한도 초과",
    }:
        code = "BUFFER_LIMIT_REACHED"
        summary = "미저장 입력의 보관 한도에 도달해 기록을 중지한 로그가 있습니다."
    elif _REPEATED_FAILURE.fullmatch(message):
        code = "DB_FAILURE_LIMIT_REACHED"
        summary = "DB 저장이 반복해서 실패하여 기록을 중지한 로그가 있습니다."
    elif message.startswith("예상하지 못한 실행 오류:"):
        code = "UNEXPECTED_ERROR"
        summary = "예상하지 못한 오류로 실행을 마치지 못한 기록이 있습니다."
    elif message.startswith("실행 오류:"):
        code = "STARTUP_FAILED"
        summary = "프로그램 실행 중 오류가 기록되었습니다. DB와 실행 환경을 확인하세요."
    elif message.startswith("저장 경로와 폴더 쓰기 권한을 확인하세요:"):
        code = "STORAGE_ACCESS_FAILED"
        summary = "저장 경로 또는 폴더 쓰기 권한을 확인해야 하는 오류 기록이 있습니다."
    elif state == "warning":
        code = "RECORDED_WARNING"
        summary = "키로거 진단 로그에 경고가 기록되어 있습니다."
    else:
        code = "RECORDED_ERROR"
        summary = "키로거 진단 로그에 오류가 기록되어 있습니다."
    return _status(state, code, summary, stamp)


class KeyloggerDiagnostics:
    """Summarize log evidence; it does not inspect or assert process liveness."""

    def __init__(self, path: Path | None = None):
        self.path = default_log_path() if path is None else Path(path)

    def read_status(self) -> dict:
        try:
            current = _read_tail(self.path)
        except (OSError, ValueError):
            return _status("unavailable", "LOG_UNAVAILABLE", _UNAVAILABLE)
        current_records = _records(current)
        if not current_records:
            code = "LOG_EMPTY" if not current else "LOG_MALFORMED"
            return _status("unavailable", code, _UNAVAILABLE)

        previous_path = self.path.with_name(self.path.name + ".1")
        try:
            previous = _read_tail(previous_path)
        except FileNotFoundError:
            previous = b""
        except (OSError, ValueError):
            return _status("unavailable", "LOG_UNAVAILABLE", _UNAVAILABLE)

        selected = None
        latest_time = None
        for stamp, level, message in _records(previous) + current_records:
            latest_time = stamp
            if level == "INFO" and message == _START:
                selected = None
                continue
            if level in {"WARNING", "ERROR", "CRITICAL"}:
                candidate = _error_summary(stamp, level, message)
                # A later warning must not hide an error in the same run.
                if selected is None or candidate["state"] == "error" or selected["state"] != "error":
                    selected = candidate
                continue
            exit_match = _EXIT.fullmatch(message) if level == "INFO" else None
            if exit_match is not None and exit_match[1].lstrip("-0"):
                # Retain a specific error cause instead of replacing it with a summary.
                if selected is None or selected["state"] != "error":
                    selected = _status(
                        "error",
                        "EXITED_WITH_ERROR",
                        "정상적으로 완료되지 않은 종료 코드가 기록되어 있습니다.",
                        stamp,
                    )
        if selected is not None:
            return selected
        return _status("no_errors", "NO_LOGGED_ERRORS", _NO_ERRORS, latest_time)
