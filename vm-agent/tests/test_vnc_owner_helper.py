"""Read-only fixtures for the VMware VNC owner PowerShell helper."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(sys.platform == "win32", "PowerShell fixture requires Windows")
class VncOwnerHelperTests(unittest.TestCase):
    def test_log_fallback_requires_exact_vmx_within_shared_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "target.vmx"
            other = root / "other.vmx"
            target.touch()
            other.touch()
            env = dict(os.environ)
            env.update(
                {
                    "ONECLICK_OWNER_TEST_TARGET": str(target),
                    "ONECLICK_OWNER_TEST_OTHER": str(other),
                    "ONECLICK_OWNER_TEST_SCRIPT": str(
                        Path(__file__).resolve().parents[1] / "Test-CosmoVncOwner.ps1"
                    ),
                }
            )
            fixture = r"""
$ErrorActionPreference = 'Stop'
function Get-CimInstance { [CmdletBinding()]param($ClassName, $Filter) throw 'Fixture: CIM unavailable' }
function Get-Process {
    [CmdletBinding()]param([int]$Id)
    if ($Id -ne 4242) { throw 'Fixture: wrong process' }
    [pscustomobject]@{ ProcessName='vmware-vmx'; StartTime=[datetime]'2026-01-01T00:00:00Z' }
}
$target = $env:ONECLICK_OWNER_TEST_TARGET
$other = $env:ONECLICK_OWNER_TEST_OTHER
$log = Join-Path (Split-Path -Parent $target) 'vmware.log'
$header = '2026-01-01T00:00:01.000Z -INFO vmware-vmx.exe 4242 [ws@4413 threadName="vmx"] Log for VMware Workstation pid=4242 version=25.0.1 build=1 option=Release'
function ConfigLine([string]$Path) {
    '2026-01-01T00:00:01.100Z -INFO vmware-vmx.exe 4242 [ws@4413 threadName="vmx"] Config file: ' + $Path
}
function Invoke-Owner([string]$Path) {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($Path))
    & $env:ONECLICK_OWNER_TEST_SCRIPT -ProcessId 4242 -VmxPathBase64 $encoded
}
Set-Content -LiteralPath $log -Value @($header, (ConfigLine $target))
"target=$(Invoke-Owner $target)"
"other=$(Invoke-Owner $other)"
Set-Content -LiteralPath $log -Value @($header, (ConfigLine $other))
"wrong_config=$(Invoke-Owner $target)"
Set-Content -LiteralPath $log -Value @($header)
"missing_config=$(Invoke-Owner $target)"
Set-Content -LiteralPath $log -Value @($header, (ConfigLine $target), (ConfigLine $other))
"ambiguous_config=$(Invoke-Owner $target)"
"""
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    fixture,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                env=env,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                [
                    "target=1",
                    "other=0",
                    "wrong_config=0",
                    "missing_config=0",
                    "ambiguous_config=0",
                ],
            )
