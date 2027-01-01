"""Verify the packaged code without launching the EXE or a keyboard listener."""

import importlib.util
import marshal
from pathlib import Path
import re
import sys
import types
import unittest
from unittest import mock

import pefile
from PyInstaller.archive.readers import CArchiveReader


ROOT = Path(__file__).resolve().parents[1]


def normalize(code):
    return code.replace(
        co_filename="",
        co_consts=tuple(
            normalize(value) if isinstance(value, types.CodeType) else value
            for value in code.co_consts
        ),
    )


def main():
    executable = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "keylogger.exe"
    with pefile.PE(str(executable), fast_load=True) as pe:
        if pe.FILE_HEADER.Machine != 0x8664 or pe.OPTIONAL_HEADER.Subsystem != 2:
            raise RuntimeError("Expected a Windows x64 windowed executable (no console)")
    archive = CArchiveReader(str(executable))
    python_libraries = sorted(
        name for name in archive.toc if re.fullmatch(r"python\d{2,}\.dll", name)
    )
    expected_library = f"python{sys.version_info.major}{sys.version_info.minor}.dll"
    if python_libraries != [expected_library]:
        raise RuntimeError(
            "Verify with the same Python major/minor as the bundle; "
            f"found {python_libraries}, verifier expects {expected_library}"
        )
    bundled = marshal.loads(archive.extract("keylogger"))
    source = compile((ROOT / "keylogger.py").read_bytes(), "keylogger.py", "exec")
    if normalize(bundled) != normalize(source):
        raise RuntimeError("Packaged code does not match keylogger.py; rebuild the EXE")
    print("Windows x64 windowed (no console) / packaged source match: PASS", flush=True)

    spec = importlib.util.spec_from_file_location(
        "packaged_keylogger_tests", ROOT / "tests" / "test_keylogger.py"
    )
    tests = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tests)

    def load_packaged_subject():
        keyboard = types.ModuleType("pynput.keyboard")
        keyboard.KeyCode = tests.FakeKeyCode
        keyboard.Key = tests.FakeKey
        keyboard.Listener = tests.forbidden_listener
        pynput = types.ModuleType("pynput")
        pynput.keyboard = keyboard
        subject = types.ModuleType("packaged_keylogger_test_subject")
        with mock.patch.dict(sys.modules, {"pynput": pynput, "pynput.keyboard": keyboard}):
            # A non-__main__ name and fake pynput prevent starting real capture.
            exec(bundled, subject.__dict__)
        return subject

    tests.load_subject = load_packaged_subject
    suite = unittest.defaultTestLoader.loadTestsFromModule(tests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
