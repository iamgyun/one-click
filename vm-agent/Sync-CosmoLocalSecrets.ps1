# Transfers only COSMOHACK VNC and host-agent credentials to WSL native storage.
# Run as the same Windows account that configured the COSMOHACK VM.
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security
. (Join-Path $PSScriptRoot 'Private-DpapiFile.ps1')

$secretDir = Join-Path $env:LOCALAPPDATA 'ONECLICK\VncSecrets'
$vncPath = Join-Path $secretDir 'cosmohack-vnc-password.dpapi'
$tokenPath = Join-Path $secretDir 'host-agent-token.dpapi'

if (-not (Test-Path -LiteralPath $vncPath -PathType Leaf)) {
    throw 'Set up the COSMOHACK VNC secret first.'
}
foreach ($path in @($secretDir, $vncPath)) {
    if ((Get-Item -LiteralPath $path -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'A COSMOHACK secret path is a reparse point.'
    }
}
if (Test-Path -LiteralPath $tokenPath) {
    if ((Get-Item -LiteralPath $tokenPath -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The host-agent token path is a reparse point.'
    }
}
if (-not $PSCmdlet.ShouldProcess('Ubuntu-22.04 native ~/cosmohack/one-click/var/local-secrets',
        'Transfer COSMOHACK VNC secret and host-agent token through process stdin')) { return }

$userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
$systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$fileAcl = [Security.AccessControl.FileSecurity]::new()
$fileAcl.SetOwner($userSid)
$fileAcl.SetAccessRuleProtection($true, $false)
foreach ($sid in @($userSid, $systemSid)) {
    $fileAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $sid, [Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow
    ))
}

function Assert-PrivateSecretAcl {
    param([Parameter(Mandatory = $true)][string]$Path)
    $acl = Get-Acl -LiteralPath $Path -ErrorAction Stop
    $owner = $acl.GetOwner([Security.Principal.SecurityIdentifier])
    $rules = @($acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier]))
    if ($owner.Value -ne $userSid.Value -or -not $acl.AreAccessRulesProtected -or $rules.Count -ne 2) {
        throw 'A COSMOHACK secret path is not restricted to this user and SYSTEM.'
    }
    $seen = @{}
    foreach ($rule in $rules) {
        $sid = $rule.IdentityReference.Value
        if ($sid -notin @($userSid.Value, $systemSid.Value) -or $seen.ContainsKey($sid) -or
            $rule.AccessControlType -ne [Security.AccessControl.AccessControlType]::Allow -or
            $rule.FileSystemRights -ne [Security.AccessControl.FileSystemRights]::FullControl -or
            $rule.IsInherited) {
            throw 'A COSMOHACK secret path has an unexpected access rule.'
        }
        $seen[$sid] = $true
    }
}

Assert-PrivateSecretAcl -Path $secretDir
Assert-PrivateSecretAcl -Path $vncPath
Remove-StalePrivateDpapiTemps -Destination $tokenPath

function Read-DpapiSecret {
    param([string]$Path)
    try {
        $cipher = [Convert]::FromBase64String([IO.File]::ReadAllText($Path, [Text.Encoding]::ASCII))
        $plain = [Security.Cryptography.ProtectedData]::Unprotect(
            $cipher, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
        )
        return ,$plain
    } catch {
        throw 'A COSMOHACK secret could not be decrypted by this Windows user.'
    }
}

function Send-SecretToWsl {
    param([string]$Kind, [byte[]]$Bytes)
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = Join-Path $env:WINDIR 'System32\wsl.exe'
    $start.Arguments = '-d Ubuntu-22.04 --cd ~ -- python3 cosmohack/one-click/infra/scripts/local_secrets.py receive ' + $Kind
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $start.RedirectStandardInput = $true
    $start.RedirectStandardOutput = $true
    $start.RedirectStandardError = $true
    $process = [Diagnostics.Process]::Start($start)
    if ($null -eq $process) { throw 'WSL secret receiver could not start.' }
    try {
        $process.StandardInput.BaseStream.Write($Bytes, 0, $Bytes.Length)
        $process.StandardInput.Close()
        if (-not $process.WaitForExit(30000)) {
            $process.Kill()
            throw 'WSL secret receiver timed out.'
        }
        # The receiver is intentionally silent. Never relay its streams.
        [void]$process.StandardOutput.ReadToEnd()
        [void]$process.StandardError.ReadToEnd()
        if ($process.ExitCode -ne 0) { throw 'WSL secret receiver failed.' }
    } finally {
        $process.Dispose()
    }
}

$vncBytes = Read-DpapiSecret -Path $vncPath
try {
    $vncText = [Text.Encoding]::ASCII.GetString($vncBytes)
    if ($vncBytes.Length -ne 8 -or $vncText -cnotmatch '^[ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789]{8}$') {
        throw 'The COSMOHACK VNC secret has an invalid format.'
    }
    if (-not (Test-Path -LiteralPath $tokenPath)) {
        $randomBytes = New-Object byte[] 32
        $rng = [Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($randomBytes) } finally { $rng.Dispose() }
        $tokenText = [BitConverter]::ToString($randomBytes).Replace('-', '').ToLowerInvariant()
        [Array]::Clear($randomBytes, 0, $randomBytes.Length)
        $tokenPlain = [Text.Encoding]::ASCII.GetBytes($tokenText)
        try {
            $tokenCipher = [Security.Cryptography.ProtectedData]::Protect(
                $tokenPlain, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
            )
            Write-PrivateDpapiFile -Destination $tokenPath -ProtectedBytes $tokenCipher -FileAcl $fileAcl
        } finally {
            [Array]::Clear($tokenPlain, 0, $tokenPlain.Length)
        }
    }
    Assert-PrivateSecretAcl -Path $tokenPath
    $tokenBytes = Read-DpapiSecret -Path $tokenPath
    try {
        $tokenText = [Text.Encoding]::ASCII.GetString($tokenBytes)
        if ($tokenBytes.Length -ne 64 -or $tokenText -cnotmatch '^[0-9a-f]{64}$') {
            throw 'The host-agent token has an invalid format.'
        }
        Send-SecretToWsl -Kind 'vnc' -Bytes $vncBytes
        Send-SecretToWsl -Kind 'host-token' -Bytes $tokenBytes
    } finally {
        [Array]::Clear($tokenBytes, 0, $tokenBytes.Length)
    }
} finally {
    [Array]::Clear($vncBytes, 0, $vncBytes.Length)
}

Write-Output 'COSMOHACK secrets were transferred to private WSL files.'
