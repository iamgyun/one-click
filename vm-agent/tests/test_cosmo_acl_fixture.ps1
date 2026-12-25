$ErrorActionPreference = 'Stop'
$path = Join-Path $env:TEMP ('cosmo-acl-fixture-' + [Guid]::NewGuid().ToString('N') + '.txt')
$replacement = $path + '.replacement'
$directory = Join-Path $env:TEMP ('cosmo-acl-dir-' + [Guid]::NewGuid().ToString('N'))
$backup = Join-Path $directory 'before.txt'
try {
    $userSid = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $systemSid = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
    $fileAcl = [Security.AccessControl.FileSecurity]::new()
    $fileAcl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @($userSid, $systemSid)) {
        $fileAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sid, [Security.AccessControl.FileSystemRights]::FullControl,
            [Security.AccessControl.AccessControlType]::Allow
        ))
    }
    $folderAcl = [Security.AccessControl.DirectorySecurity]::new()
    $folderAcl.SetAccessRuleProtection($true, $false)
    foreach ($sid in @($userSid, $systemSid)) {
        $folderAcl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sid, [Security.AccessControl.FileSystemRights]::FullControl,
            [Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit',
            [Security.AccessControl.PropagationFlags]::None,
            [Security.AccessControl.AccessControlType]::Allow
        ))
    }
    [void][IO.Directory]::CreateDirectory($directory, $folderAcl)
    if (-not (Get-Acl -LiteralPath $directory).AreAccessRulesProtected) {
        throw 'The private test directory inherited broad ACLs.'
    }
    [IO.File]::WriteAllText($path, 'fixture')
    Set-Acl -LiteralPath $path -AclObject $fileAcl -ErrorAction Stop
    [IO.File]::WriteAllText($replacement, 'updated fixture')
    Set-Acl -LiteralPath $replacement -AclObject $fileAcl -ErrorAction Stop
    [IO.File]::Replace($replacement, $path, $backup)
    if ([IO.File]::ReadAllText($path) -cne 'updated fixture' -or
        [IO.File]::ReadAllText($backup) -cne 'fixture' -or
        -not (Get-Acl -LiteralPath $path).AreAccessRulesProtected) {
        throw 'Private synthetic file replacement or backup failed.'
    }
    Write-Output 'Setting a fresh-file user and SYSTEM DACL: OK'
} finally {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Force -ErrorAction Stop
    }
    if (Test-Path -LiteralPath $replacement) {
        Remove-Item -LiteralPath $replacement -Force -ErrorAction Stop
    }
    if (Test-Path -LiteralPath $directory) {
        if (Test-Path -LiteralPath $backup) {
            Remove-Item -LiteralPath $backup -Force -ErrorAction Stop
        }
        Remove-Item -LiteralPath $directory -Force -ErrorAction Stop
    }
}
