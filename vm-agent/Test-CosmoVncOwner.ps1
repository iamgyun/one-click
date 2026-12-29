# Return only 1 or 0. The VMX path is encoded so it does not appear in argv.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateRange(1, 2147483647)]
    [int]$ProcessId,
    [Parameter(Mandatory = $true)]
    [string]$VmxPathBase64
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
    $target = [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String($VmxPathBase64))
    if (-not [IO.Path]::IsPathRooted($target) -or [IO.Path]::GetExtension($target) -ine '.vmx' -or
        -not (Test-Path -LiteralPath $target -PathType Leaf)) { throw 'Invalid target VMX.' }

    $ancestor = $target
    while ($ancestor) {
        if ((Get-Item -LiteralPath $ancestor -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'Target path has a reparse point.'
        }
        $parent = Split-Path -Parent $ancestor
        if (-not $parent -or $parent -eq $ancestor) { break }
        $ancestor = $parent
    }

    # Prefer the actual VMware process command line when Windows allows it.
    # On some Workstation installs CIM denies this field to the VM owner.
    try {
        $cimProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction Stop
        if ($null -ne $cimProcess) {
            if ($cimProcess.Name -ine 'vmware-vmx.exe') { '0'; return }
            if (-not [string]::IsNullOrWhiteSpace($cimProcess.CommandLine)) {
                $pattern = '(?i)(?<!\S)"?' + [regex]::Escape($target) + '"?(?=\s|$)'
                if ([regex]::IsMatch($cimProcess.CommandLine, $pattern)) { '1' } else { '0' }
                return
            }
        }
    } catch {
        # Read-only fallback below still checks a live VMware PID and its start time.
    }

    $process = Get-Process -Id $ProcessId -ErrorAction Stop
    if ($process.ProcessName -ine 'vmware-vmx') { throw 'Wrong process name.' }
    $start = $process.StartTime.ToUniversalTime()
    $logPath = Join-Path (Split-Path -Parent $target) 'vmware.log'
    $log = Get-Item -LiteralPath $logPath -ErrorAction Stop
    if ($log.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'VMware log is a reparse point.' }
    $header = Get-Content -LiteralPath $logPath -TotalCount 1 -ErrorAction Stop
    if ($header -notmatch '^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d+Z) -INFO vmware-vmx\.exe (\d+) \[[^\]]+\] Log for VMware Workstation pid=(\d+) version=') {
        throw 'VMware log header is missing.'
    }
    if ([int]$Matches[2] -ne $ProcessId -or [int]$Matches[3] -ne $ProcessId) {
        throw 'VMware log PID does not match the listener.'
    }
    $logStart = [DateTimeOffset]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture).UtcDateTime
    if ([Math]::Abs(($logStart - $start).TotalSeconds) -gt 30 -or $log.LastWriteTimeUtc -lt $logStart) {
        throw 'VMware log does not match this process start.'
    }

    # A log in the VM's directory is not enough: multiple VMX files can share it.
    # VMware records the selected config file near the start of each process log.
    # Without an exact match, ownership cannot be established from this fallback.
    $configLine = '^\d{4}-\d{2}-\d{2}T[^ ]+ -INFO vmware-vmx\.exe ' +
        [regex]::Escape([string]$ProcessId) + ' \[[^\]]+\] Config file: (.+)$'
    $configPaths = @()
    foreach ($line in (Get-Content -LiteralPath $logPath -TotalCount 4096 -ErrorAction Stop)) {
        if ($line -match $configLine) {
            $configPaths += $Matches[1]
        }
    }
    if ($configPaths.Count -ne 1) { throw 'VMware log does not identify one config file.' }
    $loggedConfig = [IO.Path]::GetFullPath($configPaths[0])
    if (-not [string]::Equals(
        $loggedConfig, [IO.Path]::GetFullPath($target),
        [StringComparison]::OrdinalIgnoreCase
    )) { throw 'VMware log config file does not match the target.' }
    '1'
} catch {
    '0'
}
