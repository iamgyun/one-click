# Start the fixed COSMOHACK VMware host agent on this Windows host.
# Run after the clean snapshot, guest demo, VNC 5903, and secret sync are ready.
param(
    [Parameter(Mandatory = $true)]
    [string]$GuestIp,
    [ValidateSet('clean', 'clean-tools', 'claen')]
    [string]$SnapshotName = 'clean'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security

$parsedGuestIp = $null
if (-not [Net.IPAddress]::TryParse($GuestIp, [ref]$parsedGuestIp)) {
    throw 'GuestIp must be the Windows guest VMnet1 IPv4 address.'
}
$octets = $parsedGuestIp.GetAddressBytes()
if ($octets.Length -ne 4 -or $octets[0] -ne 192 -or $octets[1] -ne 168 -or
    $octets[2] -ne 91 -or $octets[3] -lt 2 -or $octets[3] -gt 254) {
    throw 'GuestIp must be a guest address in 192.168.91.0/24, not the host address.'
}
$guestAddress = $parsedGuestIp.ToString()

$agentPath = Join-Path $PSScriptRoot 'agent.py'
$vmxPath = Join-Path $env:USERPROFILE 'Virtual Machines\COSMOHACK-Win11-Demo\COSMOHACK-Win11-Demo.vmx'
$vmDir = Split-Path -Parent $vmxPath
$vmrunCandidates = @(
    (Join-Path ${env:ProgramFiles(x86)} 'VMware\VMware Workstation\vmrun.exe'),
    (Join-Path $env:ProgramFiles 'VMware\VMware Workstation\vmrun.exe')
)
$vmrunPath = $vmrunCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
$secretDir = Join-Path $env:LOCALAPPDATA 'ONECLICK\VncSecrets'
$tokenPath = Join-Path $secretDir 'host-agent-token.dpapi'
$journalDir = Join-Path $env:LOCALAPPDATA 'ONECLICK'
$journalPath = Join-Path $journalDir 'host-agent.sqlite3'

if (-not (Test-Path -LiteralPath $agentPath -PathType Leaf)) { throw 'Host agent script is missing.' }
if (-not (Test-Path -LiteralPath $vmxPath -PathType Leaf)) { throw 'The fixed COSMOHACK VMX is missing.' }
if (-not $vmrunPath) { throw 'VMware vmrun.exe is missing.' }
if (-not (Test-Path -LiteralPath $tokenPath -PathType Leaf)) {
    throw 'Host-agent token is missing. Run Sync-CosmoLocalSecrets.ps1 first.'
}
if ((Get-Item -LiteralPath $tokenPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Host-agent token file must not be a reparse point.'
}
if ((Get-Item -LiteralPath $secretDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Host-agent secret directory must not be a reparse point.'
}
if ((Get-Item -LiteralPath $vmxPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The fixed VMX must not be a reparse point.'
}
if ((Get-Item -LiteralPath $vmDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The fixed VM directory must not be a reparse point.'
}
if (-not (Get-Command py -ErrorAction SilentlyContinue)) { throw 'Python launcher py.exe is missing.' }
if (-not (Select-String -LiteralPath $vmxPath -Pattern '^\s*RemoteDisplay\.vnc\.enabled\s*=\s*"TRUE"\s*$' -Quiet) -or
    -not (Select-String -LiteralPath $vmxPath -Pattern '^\s*RemoteDisplay\.vnc\.ip\s*=\s*"127\.0\.0\.1"\s*$' -Quiet) -or
    -not (Select-String -LiteralPath $vmxPath -Pattern '^\s*RemoteDisplay\.vnc\.port\s*=\s*"5903"\s*$' -Quiet)) {
    throw 'COSMOHACK loopback VNC 5903 is not configured. Run Enable-CosmoLocalVnc.ps1 first.'
}

$protectedBytes = $null
$tokenBytes = $null
$token = $null
try {
    $protectedBytes = [Convert]::FromBase64String([IO.File]::ReadAllText($tokenPath, [Text.Encoding]::ASCII).Trim())
    $tokenBytes = [Security.Cryptography.ProtectedData]::Unprotect(
        $protectedBytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    $token = [Text.Encoding]::ASCII.GetString($tokenBytes)
    if ($token -cnotmatch '^[0-9a-f]{64}$') {
        throw 'Host-agent token file has an invalid value.'
    }
} finally {
    if ($null -ne $tokenBytes) { [Array]::Clear($tokenBytes, 0, $tokenBytes.Length) }
    if ($null -ne $protectedBytes) { [Array]::Clear($protectedBytes, 0, $protectedBytes.Length) }
}

New-Item -ItemType Directory -Path $journalDir -Force | Out-Null
if ((Get-Item -LiteralPath $journalDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The host-agent journal directory must not be a reparse point.'
}
$names = @(
    'HOST_AGENT_TOKEN', 'VMRUN_PATH', 'VMX_PATH', 'VM_SNAPSHOT_NAME',
    'VM_READY_URL', 'HOST_AGENT_BIND', 'HOST_AGENT_PORT', 'VNC_HOST', 'VNC_PORT',
    'HOST_AGENT_DB_PATH', 'VM_ENCRYPTION_PASSWORD'
)
$originalEnvironment = @{}
foreach ($name in $names) {
    $originalEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
}

$vmPassword = $null
$passwordBstr = [IntPtr]::Zero
try {
    [Environment]::SetEnvironmentVariable('HOST_AGENT_TOKEN', $token, 'Process')
    $token = $null
    [Environment]::SetEnvironmentVariable('VMRUN_PATH', $vmrunPath, 'Process')
    [Environment]::SetEnvironmentVariable('VMX_PATH', $vmxPath, 'Process')
    [Environment]::SetEnvironmentVariable('VM_SNAPSHOT_NAME', $SnapshotName, 'Process')
    [Environment]::SetEnvironmentVariable('VM_READY_URL', "http://${guestAddress}:8765/health", 'Process')
    [Environment]::SetEnvironmentVariable('HOST_AGENT_BIND', '127.0.0.1', 'Process')
    [Environment]::SetEnvironmentVariable('HOST_AGENT_PORT', '9000', 'Process')
    [Environment]::SetEnvironmentVariable('VNC_HOST', '127.0.0.1', 'Process')
    [Environment]::SetEnvironmentVariable('VNC_PORT', '5903', 'Process')
    [Environment]::SetEnvironmentVariable('HOST_AGENT_DB_PATH', $journalPath, 'Process')

    $vmPassword = Read-Host 'VMware VM encryption password (local input only)' -AsSecureString
    if ($null -eq $vmPassword -or $vmPassword.Length -eq 0) {
        throw 'The VM encryption password is required for this vTPM demo VM.'
    }
    $passwordBstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($vmPassword)
    try {
        $plainPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordBstr)
        [Environment]::SetEnvironmentVariable('VM_ENCRYPTION_PASSWORD', $plainPassword, 'Process')
        $plainPassword = $null
    } finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordBstr)
        $passwordBstr = [IntPtr]::Zero
    }

    Write-Output "Checking COSMOHACK VM access and $SnapshotName snapshot before opening port 9000."
    & py -3 $agentPath
    if ($LASTEXITCODE -ne 0) { throw "Host agent exited with code $LASTEXITCODE." }
} finally {
    if ($passwordBstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordBstr)
    }
    if ($null -ne $vmPassword) { $vmPassword.Dispose() }
    foreach ($name in $names) {
        [Environment]::SetEnvironmentVariable($name, $originalEnvironment[$name], 'Process')
    }
    $token = $null
}
