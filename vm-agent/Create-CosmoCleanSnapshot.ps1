# Take the one COSMOHACK baseline only after its guest demo is visibly ready.
# Run as the Windows user who owns the VMware Workstation VM.
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [Parameter(Mandatory = $true)]
    [string]$GuestIp,
    [switch]$CheckVnc
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security

$parsedIp = $null
if (-not [Net.IPAddress]::TryParse($GuestIp, [ref]$parsedIp)) {
    throw 'GuestIp must be the Windows guest VMnet1 IPv4 address.'
}
$octets = $parsedIp.GetAddressBytes()
if ($octets.Length -ne 4 -or $octets[0] -ne 192 -or $octets[1] -ne 168 -or
    $octets[2] -ne 91 -or $octets[3] -lt 2 -or $octets[3] -gt 254) {
    throw 'GuestIp must be in the guest VMnet1 range 192.168.91.2-254.'
}
$guestAddress = $parsedIp.ToString()

$vmxPath = Join-Path $env:USERPROFILE 'Virtual Machines\COSMOHACK-Win11-Demo\COSMOHACK-Win11-Demo.vmx'
$vmrunCandidates = @(
    (Join-Path ${env:ProgramFiles(x86)} 'VMware\VMware Workstation\vmrun.exe'),
    (Join-Path $env:ProgramFiles 'VMware\VMware Workstation\vmrun.exe')
)
$vmrunPath = $vmrunCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
if (-not $vmrunPath) { throw 'VMware vmrun.exe is missing.' }
if (-not (Test-Path -LiteralPath $vmxPath -PathType Leaf)) { throw 'The fixed COSMOHACK VMX is missing.' }

$ancestor = $vmxPath
while ($ancestor) {
    if ((Get-Item -LiteralPath $ancestor -Force -ErrorAction Stop).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The COSMOHACK VMX or an ancestor is a reparse point.'
    }
    $parent = Split-Path -Parent $ancestor
    if (-not $parent -or $parent -eq $ancestor) { break }
    $ancestor = $parent
}

$running = @(& $vmrunPath -T ws list 2>&1)
if ($LASTEXITCODE -ne 0) { throw 'vmrun could not check the VM power state.' }
if (-not @($running | Where-Object { $_.ToString().Trim().Trim('"') -ieq $vmxPath }).Count) {
    throw 'The COSMOHACK VM must be powered on for a memory snapshot.'
}

function Get-GuestDemoResponse {
    param([Parameter(Mandatory = $true)][string]$Path)
    $uri = [Uri]("http://${guestAddress}:8765$Path")
    $request = [Net.HttpWebRequest]::Create($uri)
    $request.Proxy = $null
    $request.Method = 'GET'
    $request.Timeout = 5000
    $request.ReadWriteTimeout = 5000
    try {
        $response = $request.GetResponse()
        try {
            if ([int]$response.StatusCode -ne 200) { throw 'Unexpected guest demo HTTP status.' }
            $reader = [IO.StreamReader]::new($response.GetResponseStream(), [Text.Encoding]::UTF8)
            try { return $reader.ReadToEnd() } finally { $reader.Dispose() }
        } finally { $response.Dispose() }
    } catch {
        throw 'The guest demo did not respond from the supplied VMnet1 IP.'
    }
}

$healthBody = Get-GuestDemoResponse -Path '/health'
try { $health = $healthBody | ConvertFrom-Json } catch { throw 'The guest demo health body is not JSON.' }
if ($null -eq $health.PSObject.Properties['ready'] -or $health.ready -isnot [bool] -or -not $health.ready) {
    throw 'The guest demo is not ready; open its initial screen in the guest first.'
}
$page = Get-GuestDemoResponse -Path '/'
if ($page -notmatch '<title>ONECLICK 가상 파일 잠김 체험</title>') {
    throw 'The supplied VMnet1 IP does not show the expected guest demo.'
}

if ($CheckVnc) {
    foreach ($setting in @(
        '^\s*RemoteDisplay\.vnc\.enabled\s*=\s*"TRUE"\s*$',
        '^\s*RemoteDisplay\.vnc\.ip\s*=\s*"127\.0\.0\.1"\s*$',
        '^\s*RemoteDisplay\.vnc\.port\s*=\s*"5903"\s*$'
    )) {
        if (-not (Select-String -LiteralPath $vmxPath -Pattern $setting -Quiet)) {
            throw 'COSMOHACK VNC 5903 is not configured on the target VM.'
        }
    }
    $listeners = @(Get-NetTCPConnection -LocalPort 5903 -State Listen -ErrorAction SilentlyContinue)
    if ($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1') {
        throw 'COSMOHACK VNC must listen only on 127.0.0.1:5903.'
    }
    $ownerScript = Join-Path $PSScriptRoot 'Test-CosmoVncOwner.ps1'
    $encodedVmx = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($vmxPath))
    $owner = & $ownerScript -ProcessId $listeners[0].OwningProcess -VmxPathBase64 $encodedVmx
    if (@($owner).Count -ne 1 -or $owner -ne '1') {
        throw 'The VNC listener owner could not be matched to the COSMOHACK VM.'
    }
}

if (-not $PSCmdlet.ShouldProcess($vmxPath, 'Create powered-on clean snapshot')) { return }

$securePassword = Read-Host 'VMware VM encryption password (local input only)' -AsSecureString
if ($null -eq $securePassword -or $securePassword.Length -eq 0) {
    throw 'The VM encryption password is required for this vTPM demo VM.'
}
$passwordBstr = [IntPtr]::Zero
$plainPassword = $null
try {
    $passwordBstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($securePassword)
    $plainPassword = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordBstr)

    function Invoke-PrivateVmrun {
        param([Parameter(Mandatory = $true)][string]$Command)
        try {
            $result = @(& $vmrunPath -T ws -vp $plainPassword $Command $vmxPath 2>&1)
        } catch {
            throw "vmrun $Command failed for the fixed COSMOHACK VM."
        }
        if ($LASTEXITCODE -ne 0) { throw "vmrun $Command failed for the fixed COSMOHACK VM." }
        return $result
    }

    $before = @(Invoke-PrivateVmrun -Command 'listSnapshots')
    if (@($before | Where-Object { $_.ToString().Trim() -ieq 'clean' }).Count) {
        throw 'A clean snapshot already exists; refusing to replace it.'
    }
    try {
        $created = @(& $vmrunPath -T ws -vp $plainPassword snapshot $vmxPath clean 2>&1)
    } catch {
        throw 'vmrun could not create the COSMOHACK clean snapshot.'
    }
    if ($LASTEXITCODE -ne 0) { throw 'vmrun could not create the COSMOHACK clean snapshot.' }
    $after = @(Invoke-PrivateVmrun -Command 'listSnapshots')
    if (@($after | Where-Object { $_.ToString().Trim() -ieq 'clean' }).Count -ne 1) {
        throw 'Snapshot creation returned, but clean was not found in vmrun listSnapshots.'
    }
    Write-Output 'COSMOHACK clean snapshot appears in vmrun listSnapshots.'
} finally {
    $plainPassword = $null
    if ($passwordBstr -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordBstr)
    }
    $securePassword.Dispose()
}
