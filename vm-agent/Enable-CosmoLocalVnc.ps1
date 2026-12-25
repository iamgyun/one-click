# Enables a loopback-only VMware VNC console for the one COSMOHACK demo VM.
# Run on the Windows VMware host only after the VM is completely powered off.
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security
. (Join-Path $PSScriptRoot 'Private-DpapiFile.ps1')

$vmxPath = Join-Path $env:USERPROFILE 'Virtual Machines\COSMOHACK-Win11-Demo\COSMOHACK-Win11-Demo.vmx'
$vmDir = Split-Path -Parent $vmxPath
$secretDir = Join-Path $env:LOCALAPPDATA 'ONECLICK\VncSecrets'
$secretPath = Join-Path $secretDir 'cosmohack-vnc-password.dpapi'
$vmrunCandidates = @(
    (Join-Path ${env:ProgramFiles(x86)} 'VMware\VMware Workstation\vmrun.exe'),
    (Join-Path $env:ProgramFiles 'VMware\VMware Workstation\vmrun.exe')
)
$vmrunPath = $vmrunCandidates | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1

if (-not (Test-Path -LiteralPath $vmxPath -PathType Leaf)) { throw 'The fixed COSMOHACK VMX was not found.' }
if (-not $vmrunPath) { throw 'VMware vmrun.exe was not found.' }
# Reject a junction anywhere in the VMX parent chain, including Virtual Machines.
$ancestor = $vmxPath
while ($true) {
    if ((Get-Item -LiteralPath $ancestor -Force -ErrorAction Stop).Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw 'The VMX or an ancestor is a reparse point; refusing to change it.'
    }
    $parent = Split-Path -Parent $ancestor
    if ([string]::IsNullOrWhiteSpace($parent) -or $parent -ieq $ancestor) { break }
    $ancestor = $parent
}
if (Test-Path -LiteralPath $secretPath) { throw 'A COSMOHACK VNC secret already exists.' }
if (Select-String -LiteralPath $vmxPath -Pattern '^\s*RemoteDisplay\.vnc\.' -Quiet) {
    throw 'The VMX already contains VNC settings.'
}

# vmrun and target-directory state must show that the exact VM is powered off.
# Other research VMs may have unreadable process command lines.
$runningVms = @(& $vmrunPath -T ws list 2>&1)
if ($LASTEXITCODE -ne 0) { throw 'vmrun could not verify the powered-off state.' }
foreach ($line in $runningVms) {
    if ($line.ToString().Trim().Trim('"') -ieq $vmxPath) {
        throw 'The COSMOHACK VM is running. Power it off first.'
    }
}
$vmxProcesses = @(Get-CimInstance Win32_Process -Filter "Name = 'vmware-vmx.exe'" -ErrorAction Stop)
foreach ($process in $vmxProcesses) {
    if ([string]::IsNullOrWhiteSpace($process.CommandLine)) {
        continue
    }
    if ($process.CommandLine.IndexOf($vmxPath, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
        throw 'The COSMOHACK VM process is still running. Power it off first.'
    }
}
$stateArtifacts = @(Get-ChildItem -LiteralPath $vmDir -Force -ErrorAction Stop |
    Where-Object { $_.Name -like '*.lck' -or $_.Name -like '*.vmss' })
if ($stateArtifacts.Count -gt 0) {
    throw 'VM lock or suspended-state artifacts exist; verify a complete power off.'
}

# Refuse an existing IPv4 or IPv6 listener, including one bound elsewhere.
$portLines = @(& netstat.exe -ano -p TCP 2>&1)
if ($LASTEXITCODE -ne 0) { throw 'netstat could not verify local TCP port 5903.' }
foreach ($line in $portLines) {
    if ($line.ToString() -match '^\s*TCP\s+\S+:5903\s+') {
        throw 'A TCP endpoint already occupies port 5903.'
    }
}
# An exclusive IPv4 bind also catches wildcard listeners and a late race.
$portProbe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Parse('127.0.0.1'), 5903)
try {
    $portProbe.Start()
} catch {
    throw 'Local TCP port 5903 is occupied or unavailable.'
} finally {
    $portProbe.Stop()
}

if (-not $PSCmdlet.ShouldProcess($vmxPath, 'Back up VMX and enable loopback VNC on port 5903')) { return }

# Store the DPAPI ciphertext and exact VMX backup outside OneDrive/Git.
New-Item -ItemType Directory -Path $secretDir -Force -ErrorAction Stop | Out-Null
if ((Get-Item -LiteralPath $secretDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'The secret directory is a reparse point.'
}
$userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
$systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
$folderAcl = [Security.AccessControl.DirectorySecurity]::new()
$folderAcl.SetOwner($userSid)
$folderAcl.SetAccessRuleProtection($true, $false)
foreach ($sid in @($userSid, $systemSid)) {
    $rule = [Security.AccessControl.FileSystemAccessRule]::new(
        $sid, [Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit',
        [Security.AccessControl.PropagationFlags]::None,
        [Security.AccessControl.AccessControlType]::Allow
    )
    $folderAcl.AddAccessRule($rule)
}
Set-Acl -LiteralPath $secretDir -AclObject $folderAcl -ErrorAction Stop

$fileAcl = [Security.AccessControl.FileSecurity]::new()
$fileAcl.SetOwner($userSid)
$fileAcl.SetAccessRuleProtection($true, $false)
foreach ($sid in @($userSid, $systemSid)) {
    $rule = [Security.AccessControl.FileSystemAccessRule]::new(
        $sid, [Security.AccessControl.FileSystemRights]::FullControl,
        [Security.AccessControl.AccessControlType]::Allow
    )
    $fileAcl.AddAccessRule($rule)
}
$originalVmxAcl = Get-Acl -LiteralPath $vmxPath -ErrorAction Stop
$backupPath = Join-Path $secretDir ('COSMOHACK-Win11-Demo.vmx.before-vnc-{0}-{1}.bak' -f
    (Get-Date -Format 'yyyyMMdd-HHmmss'), [Guid]::NewGuid().ToString('N'))
try {
    Copy-Item -LiteralPath $vmxPath -Destination $backupPath -ErrorAction Stop
    Set-Acl -LiteralPath $backupPath -AclObject $fileAcl -ErrorAction Stop
} catch {
    if (Test-Path -LiteralPath $backupPath) {
        Remove-Item -LiteralPath $backupPath -Force -ErrorAction Stop
    }
    throw
}

# Classic VNC authentication uses at most eight password bytes. Rejection
# sampling avoids modulo bias while keeping all VMX characters ASCII-safe.
$alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $characters = [Collections.Generic.List[char]]::new()
    $sample = New-Object byte[] 1
    $limit = 256 - (256 % $alphabet.Length)
    while ($characters.Count -lt 8) {
        $rng.GetBytes($sample)
        if ($sample[0] -lt $limit) {
            $characters.Add($alphabet[[int]($sample[0] % $alphabet.Length)])
        }
    }
    $password = -join $characters
} finally {
    $rng.Dispose()
}

$plainBytes = [Text.Encoding]::ASCII.GetBytes($password)
$secretPublished = $false
try {
    Set-Acl -LiteralPath $vmxPath -AclObject $fileAcl -ErrorAction Stop
    $protectedBytes = [Security.Cryptography.ProtectedData]::Protect(
        $plainBytes, $null, [Security.Cryptography.DataProtectionScope]::CurrentUser
    )
    Remove-StalePrivateDpapiTemps -Destination $secretPath
    Write-PrivateDpapiFile -Destination $secretPath -ProtectedBytes $protectedBytes -FileAcl $fileAcl
    $secretPublished = $true

    # Append without rewriting the original VMX bytes or their encoding.
    $stream = [IO.File]::Open($vmxPath, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    try {
        $prefix = ''
        if ($stream.Length -gt 0) {
            [void]$stream.Seek(-1, [IO.SeekOrigin]::End)
            $lastByte = $stream.ReadByte()
            if ($lastByte -ne 10 -and $lastByte -ne 13) { $prefix = "`r`n" }
        }
        [void]$stream.Seek(0, [IO.SeekOrigin]::End)
        $lines = @(
            'RemoteDisplay.vnc.enabled = "TRUE"'
            'RemoteDisplay.vnc.ip = "127.0.0.1"'
            'RemoteDisplay.vnc.port = "5903"'
            ('RemoteDisplay.vnc.password = "{0}"' -f $password)
        )
        $settingBytes = [Text.Encoding]::ASCII.GetBytes($prefix + ($lines -join "`r`n") + "`r`n")
        $stream.Write($settingBytes, 0, $settingBytes.Length)
        $stream.Flush($true)
    } finally {
        $stream.Dispose()
    }
} catch {
    # Repair partial VMX writes from the exact backup while the VM is off.
    Copy-Item -LiteralPath $backupPath -Destination $vmxPath -Force -ErrorAction Stop
    Set-Acl -LiteralPath $vmxPath -AclObject $originalVmxAcl -ErrorAction Stop
    if ($secretPublished -and (Test-Path -LiteralPath $secretPath)) {
        Remove-Item -LiteralPath $secretPath -Force -ErrorAction Stop
    }
    throw
} finally {
    [Array]::Clear($plainBytes, 0, $plainBytes.Length)
}

Write-Output 'COSMOHACK loopback VNC settings were added to the powered-off VM.'
Write-Output "VMX backup: $backupPath"
Write-Output "DPAPI secret: $secretPath"
