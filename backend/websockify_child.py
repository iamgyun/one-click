"""Keep a Linux websockify child tied to the FastAPI process lifetime."""

from __future__ import annotations

import ctypes
import os
import signal
import sys


def main() -> None:
    if len(sys.argv) != 5 or not sys.platform.startswith("linux"):
        raise SystemExit(2)
    expected_parent = int(sys.argv[1])
    executable, bind_address, target_address = sys.argv[2:]
    if expected_parent <= 1 or not os.path.isabs(executable):
        raise SystemExit(2)

    # A normal shutdown still uses WebsockifyBridge.drain(). This covers an
    # abrupt API death, including a WSL launcher that does not run lifespan
    # cleanup. Check the parent again after prctl to close the launch race.
    libc = ctypes.CDLL(None, use_errno=True)
    prctl = libc.prctl
    prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong,
                      ctypes.c_ulong, ctypes.c_ulong]
    prctl.restype = ctypes.c_int
    if prctl(1, signal.SIGTERM, 0, 0, 0) != 0:  # PR_SET_PDEATHSIG
        raise SystemExit(2)
    if os.getppid() != expected_parent:
        raise SystemExit(2)

    os.execv(executable, [executable, bind_address, target_address])


if __name__ == "__main__":
    main()
