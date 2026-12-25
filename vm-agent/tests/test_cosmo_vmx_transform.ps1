$ErrorActionPreference = 'Stop'
. (Join-Path (Split-Path -Parent $PSScriptRoot) 'Private-CosmoVmxTransform.ps1')

$installIso = 'C:\Temp\Windows-eval.iso'
$demoIso = 'C:\Private\guest-demo.iso'
$fixtureLines = @(
    '.encoding = "windows-1252"',
    'ethernet0.connectionType = "nat"',
    'ethernet0.addressType = "generated"',
    'ethernet0.present = "TRUE"',
    'sata0:1.deviceType = "cdrom-image"',
    ('sata0:1.fileName = "{0}"' -f $installIso),
    'sata0:1.present = "TRUE"',
    'RemoteDisplay.vnc.password = "synthetic-test-value"',
    'displayName = "COSMOHACK-Win11-Demo"'
)

foreach ($newline in @("`r`n", "`n")) {
    $original = ($fixtureLines -join $newline) + $newline
    $updated = Convert-CosmoVmxText -Text $original -InstallIso $installIso -DemoIso $demoIso
    if ($updated -cnotmatch 'ethernet0\.connectionType = "custom"' -or
        $updated -cnotmatch 'ethernet0\.vnet = "VMnet1"' -or
        $updated -cnotmatch ([regex]::Escape('sata0:1.fileName = "' + $demoIso + '"'))) {
        throw 'The VMX fixture was not transformed as expected.'
    }
    if ($updated -cnotmatch [regex]::Escape('RemoteDisplay.vnc.password = "synthetic-test-value"')) {
        throw 'An unrelated VMX line changed.'
    }
    foreach ($key in @('copy', 'paste', 'dnd', 'hgfs')) {
        if ($updated -cnotmatch [regex]::Escape("isolation.tools.$key.disable = `"TRUE`"")) {
            throw "Host isolation $key was not enabled."
        }
    }
    if ((Convert-CosmoVmxText -Text $updated -InstallIso $installIso -DemoIso $demoIso) -cne $updated) {
        throw 'A second transform must be an exact no-op.'
    }
    foreach ($conflict in @(
        $updated.Replace('isolation.tools.copy.disable = "TRUE"', 'isolation.tools.copy.disable = "FALSE"'),
        ($updated + 'sharedFolder0.hostPath = "C:\Host"' + $newline),
        ($updated + 'isolation.tools.copy.disable = "TRUE"' + $newline)
    )) {
        $rejected = $false
        try { [void](Convert-CosmoVmxText -Text $conflict -InstallIso $installIso -DemoIso $demoIso) }
        catch { $rejected = $true }
        if (-not $rejected) { throw 'Conflicting or shared-folder VMX settings must be rejected.' }
    }
    $unexpected = $original.Replace('ethernet0.connectionType = "nat"', 'ethernet0.connectionType = "bridged"')
    $rejected = $false
    try { [void](Convert-CosmoVmxText -Text $unexpected -InstallIso $installIso -DemoIso $demoIso) }
    catch { $rejected = $true }
    if (-not $rejected) { throw 'An unexpected network state must be rejected.' }
}

Write-Output 'COSMOHACK VMX fixture transform and no-op rerun: OK'
