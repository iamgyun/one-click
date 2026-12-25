# Internal file helpers. Callers supply only their own fixed COSMOHACK paths.
function Write-PrivateDpapiFile {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Destination,
        [Parameter(Mandatory = $true)][byte[]]$ProtectedBytes,
        [Parameter(Mandatory = $true)][Security.AccessControl.FileSecurity]$FileAcl
    )

    # A same-directory rename publishes a complete, ACL-restricted file.
    # File.Move refuses to overwrite a destination created by another run.
    $parent = Split-Path -Parent $Destination
    $leaf = Split-Path -Leaf $Destination
    $temporary = Join-Path $parent ('.{0}.tmp-{1}' -f $leaf, [Guid]::NewGuid().ToString('N'))
    $bytes = [Text.Encoding]::ASCII.GetBytes([Convert]::ToBase64String($ProtectedBytes))
    try {
        $stream = [IO.File]::Open($temporary, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        try {
            $stream.Write($bytes, 0, $bytes.Length)
            $stream.Flush($true)
        } finally {
            $stream.Dispose()
        }
        Set-Acl -LiteralPath $temporary -AclObject $FileAcl -ErrorAction Stop
        [IO.File]::Move($temporary, $Destination)
    } finally {
        if (Test-Path -LiteralPath $temporary) {
            Remove-Item -LiteralPath $temporary -Force -ErrorAction Stop
        }
        [Array]::Clear($bytes, 0, $bytes.Length)
    }
}

function Remove-StalePrivateDpapiTemps {
    [CmdletBinding()]
    param([Parameter(Mandatory = $true)][string]$Destination)

    $parent = Split-Path -Parent $Destination
    $leaf = Split-Path -Leaf $Destination
    $cutoff = (Get-Date).ToUniversalTime().AddMinutes(-10)
    foreach ($candidate in @(Get-ChildItem -LiteralPath $parent -Filter ('.{0}.tmp-*' -f $leaf) -File -Force -ErrorAction Stop)) {
        if ($candidate.Attributes -band [IO.FileAttributes]::ReparsePoint) {
            throw 'A private temporary file is a reparse point.'
        }
        if ($candidate.LastWriteTimeUtc -lt $cutoff) {
            Remove-Item -LiteralPath $candidate.FullName -Force -ErrorAction Stop
        }
    }
}
