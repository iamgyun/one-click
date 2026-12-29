# Read-only checks for the local VM configuration used by issue #3.
# Snapshot metadata is not a substitute for a manual restore test in Workstation.
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [ValidateNotNullOrEmpty()]
    [string]$VmxPath,
    [ValidateNotNullOrEmpty()]
    [string]$HostOnlyVnet = 'VMnet1',
    [ValidateRange(1, 65535)]
    [int]$VncPort = 5903
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if ([IO.Path]::GetExtension($VmxPath) -ine '.vmx' -or
    -not (Test-Path -LiteralPath $VmxPath -PathType Leaf)) {
    throw 'VmxPath must point to an existing .vmx file.'
}
$vmsdPath = [IO.Path]::ChangeExtension($VmxPath, '.vmsd')
if (-not (Test-Path -LiteralPath $vmsdPath -PathType Leaf)) {
    throw 'Snapshot metadata (.vmsd) is missing. Check Snapshot Manager.'
}

$vmxLines = @(Get-Content -LiteralPath $VmxPath)
$vmsdLines = @(Get-Content -LiteralPath $vmsdPath)

function Assert-VmxSetting {
    param(
        [Parameter(Mandatory = $true)][AllowEmptyString()][string[]]$Lines,
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$Expected
    )
    $namePattern = '^\s*{0}\s*=' -f [regex]::Escape($Name)
    $valuePattern = '^\s*{0}\s*=\s*"{1}"\s*$' -f
        [regex]::Escape($Name), [regex]::Escape($Expected)
    $settingLines = @($Lines | Where-Object { $_ -match $namePattern })
    if ($settingLines.Count -ne 1 -or $settingLines[0] -notmatch $valuePattern) {
        throw "Expected exactly one safe $Name setting."
    }
}

Assert-VmxSetting -Lines $vmxLines -Name 'ethernet0.connectionType' -Expected 'custom'
Assert-VmxSetting -Lines $vmxLines -Name 'ethernet0.vnet' -Expected $HostOnlyVnet
Assert-VmxSetting -Lines $vmxLines -Name 'RemoteDisplay.vnc.enabled' -Expected 'TRUE'
Assert-VmxSetting -Lines $vmxLines -Name 'RemoteDisplay.vnc.ip' -Expected '127.0.0.1'
Assert-VmxSetting -Lines $vmxLines -Name 'RemoteDisplay.vnc.port' -Expected ([string]$VncPort)

foreach ($feature in @('copy', 'paste', 'dnd', 'hgfs')) {
    Assert-VmxSetting -Lines $vmxLines -Name "isolation.tools.$feature.disable" -Expected 'TRUE'
}
if (@($vmxLines | Where-Object { $_ -match '^\s*sharedFolder' }).Count -ne 0) {
    throw 'Shared-folder settings must be removed from the VMX.'
}

# Check only that VNC authentication is configured; never print its value.
$passwordLines = @($vmxLines | Where-Object {
    $_ -match '^\s*RemoteDisplay\.vnc\.password\s*='
})
if ($passwordLines.Count -ne 1 -or
    $passwordLines[0] -notmatch '^\s*RemoteDisplay\.vnc\.password\s*=\s*"[^"]+"\s*$') {
    throw 'The local VNC password setting is missing or duplicated.'
}

$snapshotNames = @(
    foreach ($line in $vmsdLines) {
        $found = [regex]::Match($line, '^\s*snapshot[0-9]+\.displayName\s*=\s*"([^"]+)"\s*$')
        if ($found.Success) { $found.Groups[1].Value }
    }
)
if (@($snapshotNames | Where-Object { $_ -ceq 'clean' }).Count -ne 1) {
    throw 'Exactly one clean snapshot must appear in local snapshot metadata.'
}

Write-Output 'PASS: configured VMnet, loopback VNC, host isolation, and clean metadata.'
Write-Output 'NEXT: confirm the VMnet mode and clean restore in Workstation.'
