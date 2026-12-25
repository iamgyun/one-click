# Uses only disposable data in Windows TEMP; never opens a real COSMOHACK secret.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'Private-DpapiFile.ps1')

$directory = Join-Path $env:TEMP ('oneclick-dpapi-test-' + [Guid]::NewGuid().ToString('N'))
$destination = Join-Path $directory 'dummy.dpapi'
New-Item -ItemType Directory -Path $directory -ErrorAction Stop | Out-Null
try {
    $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $fileAcl = [Security.AccessControl.FileSecurity]::new()
    $fileAcl.SetOwner($userSid)
    $fileAcl.SetAccessRuleProtection($true, $false)
    $fileAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $userSid, [Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow
    ))

    $dummy = [Text.Encoding]::ASCII.GetBytes('disposable-test-value')
    $cipher = [Security.Cryptography.ProtectedData]::Protect(
        $dummy, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    Write-PrivateDpapiFile -Destination $destination -ProtectedBytes $cipher -FileAcl $fileAcl
    if (-not (Test-Path -LiteralPath $destination -PathType Leaf)) { throw 'Final file missing.' }
    if (-not (Get-Acl -LiteralPath $destination).AreAccessRulesProtected) { throw 'Final ACL is inherited.' }
    $stored = [Convert]::FromBase64String([IO.File]::ReadAllText($destination, [Text.Encoding]::ASCII))
    $restored = [Security.Cryptography.ProtectedData]::Unprotect(
        $stored, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    if ([Convert]::ToBase64String($dummy) -cne [Convert]::ToBase64String($restored)) {
        throw 'Disposable DPAPI round trip failed.'
    }
    $before = [IO.File]::ReadAllBytes($destination)
    $refused = $false
    try {
        Write-PrivateDpapiFile -Destination $destination -ProtectedBytes $cipher -FileAcl $fileAcl
    } catch {
        $refused = $true
    }
    if (-not $refused -or [Convert]::ToBase64String($before) -cne
            [Convert]::ToBase64String([IO.File]::ReadAllBytes($destination))) {
        throw 'Existing final file was overwritten.'
    }
    if (@(Get-ChildItem -LiteralPath $directory -Filter '.dummy.dpapi.tmp-*' -Force).Count -ne 0) {
        throw 'Failed publication left a temporary file.'
    }

    $stale = Join-Path $directory '.dummy.dpapi.tmp-old'
    [IO.File]::WriteAllText($stale, 'disposable', [Text.Encoding]::ASCII)
    (Get-Item -LiteralPath $stale).LastWriteTimeUtc = (Get-Date).ToUniversalTime().AddMinutes(-20)
    Remove-StalePrivateDpapiTemps -Destination $destination
    if (Test-Path -LiteralPath $stale) { throw 'Stale temporary file was not removed.' }
    [Array]::Clear($dummy, 0, $dummy.Length)
    [Array]::Clear($restored, 0, $restored.Length)
    Write-Output 'Private DPAPI temporary publication: OK'
} finally {
    foreach ($item in @(Get-ChildItem -LiteralPath $directory -Force -ErrorAction SilentlyContinue)) {
        if ($item.PSIsContainer) { throw 'Unexpected test subdirectory; refusing cleanup.' }
        Remove-Item -LiteralPath $item.FullName -Force -ErrorAction Stop
    }
    Remove-Item -LiteralPath $directory -Force -ErrorAction Stop
}
