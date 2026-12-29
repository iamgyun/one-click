import subprocess
import sys

import pytest

from app.config import BACKEND_DIR
from app.runtime_lock import LOCK_MESSAGE, RuntimeLock


def child_acquire(database):
    return subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; from pathlib import Path; from app.runtime_lock import RuntimeLock; "
                "lock=RuntimeLock(Path(sys.argv[1])); lock.acquire(); "
                "print('acquired'); lock.release()"
            ),
            str(database),
        ],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=5,
    )


def test_one_process_owns_runtime_until_release(tmp_path):
    database = tmp_path / "nested" / "private.sqlite3"
    with RuntimeLock(database) as held:
        assert held.path.parent == database.parent
        result = child_acquire(database)
        assert result.returncode != 0
        assert LOCK_MESSAGE in result.stderr
        assert str(database) not in result.stderr
        assert not database.exists()
    result = child_acquire(database)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "acquired"


def test_duplicate_holder_does_not_release_existing_lock(tmp_path):
    database = tmp_path / "oneclick.sqlite3"
    first = RuntimeLock(database).acquire()
    try:
        second = RuntimeLock(database)
        with pytest.raises(RuntimeError, match="Another API runtime"):
            second.acquire()
        second.release()
        assert child_acquire(database).returncode != 0
        assert first.acquire() is first
    finally:
        first.release()
        first.release()
    assert child_acquire(database).returncode == 0


def test_process_exit_releases_runtime_lock(tmp_path):
    database = tmp_path / "oneclick.sqlite3"
    process = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            (
                "import os,sys; from pathlib import Path; "
                "from app.runtime_lock import RuntimeLock; "
                "lock=RuntimeLock(Path(sys.argv[1])); lock.acquire(); print('held',flush=True); "
                "sys.stdin.readline(); os._exit(19)"
            ),
            str(database),
        ],
        cwd=BACKEND_DIR,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert process.stdout.readline().strip() == "held"
        assert child_acquire(database).returncode != 0
        stdout, stderr = process.communicate("exit\n", timeout=5)
        assert process.returncode == 19, (stdout, stderr)
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
    assert child_acquire(database).returncode == 0
