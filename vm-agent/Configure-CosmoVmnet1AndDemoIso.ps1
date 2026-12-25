# Configure only the powered-off COSMOHACK VM for its demo network, CD, and
# host/guest isolation. A rerun can add missing isolation settings.
# The evaluation ISO remains on the host; a verified copy of the demo ISO is
# placed outside OneDrive before the VMX points to it.
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -ne 'Desktop' -or $PSVersionTable.PSVersion.Major -ne 5) {
    throw 'Run this helper with Windows PowerShell 5.1 (powershell.exe), not pwsh.'
}
. (Join-Path $PSScriptRoot 'Private-CosmoVmxTransform.ps1')

$vmxPath = Join-Path $env:USERPROFILE 'Virtual Machines\COSMOHACK-Win11-Demo\COSMOHACK-Win11-Demo.vmx'
$vmDir = Split-Path -Parent $vmxPath
$installIso = Join-Path $env:USERPROFILE 'Downloads\Win11_Enterprise_Eval_KO_x64.iso'
$sourceIso = Join-Path (Split-Path -Parent $PSScriptRoot) 'var\guest-demo.iso'
$oneclickDir = Join-Path $env:LOCALAPPDATA 'ONECLICK'
$mediaDir = Join-Path $oneclickDir 'Media'
$backupDir = Join-Path $oneclickDir 'VmConfigBackups'
$demoIso = Join-Path $mediaDir 'guest-demo.iso'
$isoSha256 = '77B1015C73B03F6EF5AA0C30097BE92CB6DCFECB50EFAA3C6931E60ACD43FC49'
$vmrunCandidates = @(
    (Join-Path ${env:ProgramFiles(x86)} 'VMware\VMware Workstation\vmrun.exe'),
    (Join-Path $env:ProgramFiles 'VMware\VMware Workstation\vmrun.exe')
)
$vmrunPath = $vmrunCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1

function Assert-NoReparseInPath {
    param([Parameter(Mandatory = $true)][string]$Path)
    $currentPath = $Path
    while (-not [string]::IsNullOrWhiteSpace($currentPath)) {
        $item = Get-Item -LiteralPath $currentPath -Force -ErrorAction Stop
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'A COSMOHACK VM path is a reparse point.'
        }
        $parentPath = Split-Path -Path $item.FullName -Parent
        if ($parentPath -eq $item.FullName) { break }
        $currentPath = $parentPath
    }
}

function Assert-CosmoPoweredOff {
    $runningVms = @(& $vmrunPath -T ws list 2>&1)
    if ($LASTEXITCODE -ne 0) { throw 'vmrun could not verify the powered-off state.' }
    foreach ($line in $runningVms) {
        if ($line.ToString().Trim().Trim('"') -ieq $vmxPath) {
            throw 'The COSMOHACK VM is running. Shut it down completely first.'
        }
    }
    foreach ($process in @(Get-CimInstance Win32_Process -Filter "Name = 'vmware-vmx.exe'" -ErrorAction Stop)) {
        if (-not [string]::IsNullOrWhiteSpace($process.CommandLine) -and
            $process.CommandLine.IndexOf($vmxPath, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            throw 'The COSMOHACK VM process is still running.'
        }
    }
    $stateArtifacts = @(Get-ChildItem -LiteralPath $vmDir -Force -ErrorAction Stop |
        Where-Object { $_.Name -like '*.lck' -or $_.Name -like '*.vmss' })
    if ($stateArtifacts.Count -gt 0) {
        throw 'COSMOHACK lock or suspended-state files remain; verify full power off.'
    }
}

function Get-CosmoSha256Hex {
    param([Parameter(Mandatory = $true)][string]$Path)
    $hashAlgorithm = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try {
        return [BitConverter]::ToString($hashAlgorithm.ComputeHash($stream)).Replace('-', '')
    } finally {
        $stream.Dispose()
        $hashAlgorithm.Dispose()
    }
}

if (-not (Test-Path -LiteralPath $vmxPath -PathType Leaf)) { throw 'The fixed COSMOHACK VMX is missing.' }
if (-not $vmrunPath) { throw 'VMware vmrun.exe is missing.' }
if (-not (Test-Path -LiteralPath $sourceIso -PathType Leaf)) { throw 'The prepared guest-demo.iso is missing.' }
Assert-NoReparseInPath -Path $vmxPath
if ((Get-Item -LiteralPath $sourceIso -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The demo ISO is a reparse point.'
}
if ((Get-CosmoSha256Hex -Path $sourceIso) -cne $isoSha256) {
    throw 'The prepared demo ISO differs from the validated ISO.'
}

$vmnet1 = Get-NetAdapter -Name 'VMware Network Adapter VMnet1' -ErrorAction Stop
$vmnet1Ip = @(Get-NetIPAddress -InterfaceIndex $vmnet1.ifIndex -AddressFamily IPv4 -ErrorAction Stop |
    Where-Object { $_.IPAddress -eq '192.168.91.1' -and $_.PrefixLength -eq 24 })
if ($vmnet1Ip.Count -ne 1) { throw 'VMnet1 is not the verified 192.168.91.1/24 host-only network.' }
Assert-CosmoPoweredOff

# Latin-1 round-trips arbitrary VMX bytes while replacing only verified ASCII lines.
$encoding = [Text.Encoding]::GetEncoding(28591)
$vmxText = $encoding.GetString([IO.File]::ReadAllBytes($vmxPath))
$updatedText = Convert-CosmoVmxText -Text $vmxText -InstallIso $installIso -DemoIso $demoIso
if ($updatedText -ceq $vmxText) {
    Write-Output 'COSMOHACK VMnet1, demo ISO, and host isolation settings are already present; no change needed.'
    return
}

if (-not $PSCmdlet.ShouldProcess($vmxPath,
        'Back up VMX, select VMnet1, mount verified demo ISO, and disable host integration')) { return }

$userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
$systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$folderAcl = [Security.AccessControl.DirectorySecurity]::new()
$folderAcl.SetAccessRuleProtection($true, $false)
$fileAcl = [Security.AccessControl.FileSecurity]::new()
$fileAcl.SetAccessRuleProtection($true, $false)
foreach ($sid in @($userSid, $systemSid)) {
    $folderAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $sid, [Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit',
        [Security.AccessControl.PropagationFlags]::None,
        [Security.AccessControl.AccessControlType]::Allow
    ))
    $fileAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $sid, [Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow
    ))
}

if (-not (Test-Path -LiteralPath $oneclickDir -PathType Container)) {
    [void][IO.Directory]::CreateDirectory($oneclickDir, $folderAcl)
}
if ((Get-Item -LiteralPath $oneclickDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The ONECLICK directory is a reparse point.'
}
foreach ($directory in @($mediaDir, $backupDir)) {
    if (-not (Test-Path -LiteralPath $directory -PathType Container)) {
        [void][IO.Directory]::CreateDirectory($directory, $folderAcl)
    }
    $item = Get-Item -LiteralPath $directory -Force -ErrorAction Stop
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'A private COSMOHACK output directory is a reparse point.'
    }
    $actualAcl = Get-Acl -LiteralPath $directory -ErrorAction Stop
    if (-not $actualAcl.AreAccessRulesProtected -or
        $actualAcl.GetOwner([Security.Principal.SecurityIdentifier]).Value -ne $userSid.Value) {
        throw 'A private COSMOHACK output directory has an unexpected ACL.'
    }
    foreach ($rule in $actualAcl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])) {
        if ($rule.AccessControlType -eq [Security.AccessControl.AccessControlType]::Allow -and
            $rule.IdentityReference.Value -notin @($userSid.Value, $systemSid.Value)) {
            throw 'A private COSMOHACK output directory grants access to an unexpected principal.'
        }
    }
}

if (Test-Path -LiteralPath $demoIso) {
    if ((Get-Item -LiteralPath $demoIso -Force).Attributes -band [IO.FileAttributes]::ReparsePoint -or
        (Get-CosmoSha256Hex -Path $demoIso) -cne $isoSha256) {
        throw 'The existing private demo ISO is unexpected.'
    }
} else {
    $isoTemporary = Join-Path $mediaDir ('.guest-demo.iso.tmp-' + [Guid]::NewGuid().ToString('N'))
    try {
        [IO.File]::Copy($sourceIso, $isoTemporary, $false)
        Set-Acl -LiteralPath $isoTemporary -AclObject $fileAcl -ErrorAction Stop
        if ((Get-CosmoSha256Hex -Path $isoTemporary) -cne $isoSha256) {
            throw 'The copied demo ISO did not match the validated image.'
        }
        [IO.File]::Move($isoTemporary, $demoIso)
    } finally {
        if (Test-Path -LiteralPath $isoTemporary) { Remove-Item -LiteralPath $isoTemporary -Force -ErrorAction Stop }
    }
}

$backupPath = Join-Path $backupDir ('COSMOHACK-Win11-Demo.vmx.before-vmnet1-{0}-{1}.bak' -f
    (Get-Date -Format 'yyyyMMdd-HHmmss'), [Guid]::NewGuid().ToString('N'))
$vmxTemporary = Join-Path $vmDir ('.COSMOHACK-Win11-Demo.vmx.tmp-' + [Guid]::NewGuid().ToString('N'))
try {
    $updatedBytes = $encoding.GetBytes($updatedText)
    $stream = [IO.File]::Open($vmxTemporary, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
    try {
        $stream.Write($updatedBytes, 0, $updatedBytes.Length)
        $stream.Flush($true)
    } finally {
        $stream.Dispose()
    }
    Set-Acl -LiteralPath $vmxTemporary -AclObject $fileAcl -ErrorAction Stop
    Assert-CosmoPoweredOff
    # ReplaceFile publishes the new VMX and creates its backup in one operation.
    [IO.File]::Replace($vmxTemporary, $vmxPath, $backupPath)
} finally {
    if (Test-Path -LiteralPath $vmxTemporary) { Remove-Item -LiteralPath $vmxTemporary -Force -ErrorAction Stop }
}

Write-Output 'COSMOHACK VMnet1, demo ISO, and disabled host integration are configured.'
Write-Output "Private VMX backup: $backupPath"
Write-Output "Private demo ISO: $demoIso"
