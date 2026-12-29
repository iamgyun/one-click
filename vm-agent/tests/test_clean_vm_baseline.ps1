$ErrorActionPreference = 'Stop'
$checker = Join-Path (Split-Path -Parent $PSScriptRoot) 'Test-CleanVmBaseline.ps1'
$testRoot = [IO.Path]::GetFullPath($PSScriptRoot)
$fixtureDirectory = Join-Path $testRoot ('.tmp-clean-baseline-' + [guid]::NewGuid().ToString('N'))
$vmxPath = Join-Path $fixtureDirectory 'demo.vmx'
$vmsdPath = Join-Path $fixtureDirectory 'demo.vmsd'

$safeVmx = @(
    'ethernet0.connectionType = "custom"'
    'ethernet0.vnet = "VMnet1"'
    'RemoteDisplay.vnc.enabled = "TRUE"'
    'RemoteDisplay.vnc.ip = "127.0.0.1"'
    'RemoteDisplay.vnc.port = "5903"'
    'RemoteDisplay.vnc.password = "synthetic-test-value"'
    'isolation.tools.copy.disable = "TRUE"'
    'isolation.tools.paste.disable = "TRUE"'
    'isolation.tools.dnd.disable = "TRUE"'
    'isolation.tools.hgfs.disable = "TRUE"'
)
$safeVmsd = @(
    'snapshot0.displayName = "clean"'
    'snapshot1.displayName = "clean-tools"'
)

function Write-Fixture {
    param([string[]]$VmxLines, [string[]]$VmsdLines = $safeVmsd)
    Set-Content -LiteralPath $vmxPath -Value $VmxLines -Encoding Ascii
    Set-Content -LiteralPath $vmsdPath -Value $VmsdLines -Encoding Ascii
}

function Assert-Rejected {
    param([string]$Case, [string]$ExpectedMessage)
    $rejected = $false
    try { & $checker -VmxPath $vmxPath | Out-Null }
    catch {
        if ($_.Exception.Message -ne $ExpectedMessage) {
            throw ('Unexpected error for {0}: {1}' -f $Case, $_.Exception.Message)
        }
        $rejected = $true
    }
    if (-not $rejected) { throw "Unsafe fixture passed: $Case" }
}

function Assert-Passed {
    param(
        [string]$Case,
        [string]$HostOnlyVnet = 'VMnet1',
        [int]$VncPort = 5903
    )
    $output = @(& $checker -VmxPath $vmxPath -HostOnlyVnet $HostOnlyVnet -VncPort $VncPort)
    if ($output.Count -ne 2 -or $output[0] -notmatch '^PASS:') {
        throw "Safe fixture did not pass: $Case"
    }
}

[void][IO.Directory]::CreateDirectory($fixtureDirectory)
try {
    Write-Fixture -VmxLines $safeVmx
    Assert-Passed -Case 'baseline'

    Write-Fixture -VmxLines (@($safeVmx[0..2]) + @('') + @($safeVmx[3..($safeVmx.Count - 1)]))
    Assert-Passed -Case 'blank VMX line between settings'

    $customVmx = @($safeVmx -replace 'VMnet1', 'VMnet42' -replace '"5903"', '"5942"')
    Write-Fixture -VmxLines $customVmx
    Assert-Passed -Case 'custom VMnet and VNC port' -HostOnlyVnet 'VMnet42' -VncPort 5942

    Write-Fixture -VmxLines @($safeVmx | Where-Object {
        $_ -notmatch '^isolation\.tools\.copy\.disable'
    })
    Assert-Rejected -Case 'missing copy isolation' -ExpectedMessage 'Expected exactly one safe isolation.tools.copy.disable setting.'

    Write-Fixture -VmxLines @($safeVmx -replace
        'RemoteDisplay\.vnc\.ip = "127\.0\.0\.1"',
        'RemoteDisplay.vnc.ip = "0.0.0.0"')
    Assert-Rejected -Case 'public VNC bind' -ExpectedMessage 'Expected exactly one safe RemoteDisplay.vnc.ip setting.'

    Write-Fixture -VmxLines ($safeVmx + 'sharedFolder0.hostPath = "C:\Host"')
    Assert-Rejected -Case 'shared folder' -ExpectedMessage 'Shared-folder settings must be removed from the VMX.'

    Write-Fixture -VmxLines ($safeVmx + 'sharedFolder.maxNum = "1"')
    Assert-Rejected -Case 'shared folder maxNum' -ExpectedMessage 'Shared-folder settings must be removed from the VMX.'

    Write-Fixture -VmxLines ($safeVmx + 'RemoteDisplay.vnc.port = "5903"')
    Assert-Rejected -Case 'duplicate setting' -ExpectedMessage 'Expected exactly one safe RemoteDisplay.vnc.port setting.'

    Write-Fixture -VmxLines $safeVmx -VmsdLines @('snapshot0.displayName = "clean-tools"')
    Assert-Rejected -Case 'missing clean snapshot' -ExpectedMessage 'Exactly one clean snapshot must appear in local snapshot metadata.'

    Write-Fixture -VmxLines $safeVmx -VmsdLines ($safeVmsd + 'snapshot2.displayName = "clean"')
    Assert-Rejected -Case 'duplicate clean snapshot' -ExpectedMessage 'Exactly one clean snapshot must appear in local snapshot metadata.'

    Write-Fixture -VmxLines $safeVmx
    Remove-Item -LiteralPath $vmsdPath
    Assert-Rejected -Case 'missing snapshot metadata file' -ExpectedMessage 'Snapshot metadata (.vmsd) is missing. Check Snapshot Manager.'

    Write-Output 'Clean VM baseline fixtures: OK'
} finally {
    $resolvedFixture = [IO.Path]::GetFullPath($fixtureDirectory)
    $expectedPrefix = $testRoot.TrimEnd([IO.Path]::DirectorySeparatorChar) +
        [IO.Path]::DirectorySeparatorChar + '.tmp-clean-baseline-'
    if (-not $resolvedFixture.StartsWith($expectedPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Refusing to remove a fixture outside the test directory.'
    }
    Remove-Item -LiteralPath $resolvedFixture -Recurse -Force
}
