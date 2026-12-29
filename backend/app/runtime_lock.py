"""One lifecycle worker and owned screen bridge per SQLite database."""

import os
from pathlib import Path
from typing import BinaryIO

LOCK_MESSAGE = "Another API runtime owns this database, or its runtime lock is unavailable."


class RuntimeLock:
    def __init__(self, database_path: Path) -> None:
        self.path = Path(str(Path(database_path).resolve()) + ".runtime.lock")
        self._handle: BinaryIO | None = None

    def acquire(self) -> RuntimeLock:
        if self._handle is not None:
            return self
        handle = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.path.open("a+b", buffering=0)
            if os.name == "nt":
                import msvcrt

                if handle.seek(0, os.SEEK_END) == 0:
                    handle.write(b"0")
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            if handle is not None:
                handle.close()
            raise RuntimeError(LOCK_MESSAGE) from None
        self._handle = handle
        return self

    def release(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> RuntimeLock:
        return self.acquire()

    def __exit__(self, _type, _value, _traceback) -> None:
        self.release()
