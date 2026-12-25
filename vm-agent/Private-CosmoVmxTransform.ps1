# Pure VMX text transform for the one COSMOHACK VM. No files or VMware calls.
function Get-SingleCosmoVmxLine {
    param([string]$Text, [string]$Key)
    $pattern = '(?m)^' + [regex]::Escape($Key) + '\s*=\s*"([^"\r\n]*)"\r?$'
    $matches = [regex]::Matches($Text, $pattern)
    if ($matches.Count -ne 1) { throw "Expected exactly one $Key setting in the COSMOHACK VMX." }
    return $matches[0]
}

function Replace-CosmoVmxMatch {
    param([string]$Text, [System.Text.RegularExpressions.Match]$Match, [string]$Replacement)
    return $Text.Substring(0, $Match.Index) + $Replacement + $Text.Substring($Match.Index + $Match.Length)
}

function Add-CosmoHostIsolationText {
    param([Parameter(Mandatory = $true)][string]$Text)

    # A configured shared folder exposes host files to the guest. Refuse to
    # guess which existing share can be removed safely.
    if ([regex]::IsMatch($Text, '(?im)^\s*sharedFolder(?:\d+|\.)')) {
        throw 'COSMOHACK VMX contains shared-folder settings; remove them explicitly first.'
    }

    $missing = [Collections.Generic.List[string]]::new()
    foreach ($key in @(
        'isolation.tools.copy.disable',
        'isolation.tools.paste.disable',
        'isolation.tools.dnd.disable',
        'isolation.tools.hgfs.disable'
    )) {
        $anyLines = [regex]::Matches($Text, '(?im)^\s*' + [regex]::Escape($key) + '\s*=')
        $validLines = [regex]::Matches($Text,
            '(?m)^' + [regex]::Escape($key) + '\s*=\s*"([^"\r\n]*)"\r?$')
        if ($anyLines.Count -ne $validLines.Count -or $validLines.Count -gt 1) {
            throw "COSMOHACK VMX has an ambiguous $key setting."
        }
        if ($validLines.Count -eq 1) {
            if ($validLines[0].Groups[1].Value -cne 'TRUE') {
                throw "COSMOHACK VMX has a conflicting $key setting."
            }
        } else {
            $missing.Add($key + ' = "TRUE"')
        }
    }
    if ($missing.Count -eq 0) { return $Text }

    $newline = if ($Text.Contains("`r`n")) { "`r`n" } else { "`n" }
    $prefix = if ($Text.EndsWith("`n")) { '' } else { $newline }
    return $Text + $prefix + ($missing -join $newline) + $newline
}

function Convert-CosmoVmxText {
    param(
        [Parameter(Mandatory = $true)][string]$Text,
        [Parameter(Mandatory = $true)][string]$InstallIso,
        [Parameter(Mandatory = $true)][string]$DemoIso
    )

    if ($DemoIso -match '["\r\n]' -or $InstallIso -match '["\r\n]') {
        throw 'A COSMOHACK ISO path contains invalid VMX characters.'
    }
    $networkLine = Get-SingleCosmoVmxLine -Text $Text -Key 'ethernet0.connectionType'
    if ((Get-SingleCosmoVmxLine -Text $Text -Key 'ethernet0.present').Groups[1].Value -cne 'TRUE') {
        throw 'The first COSMOHACK adapter is not present.'
    }
    if ([regex]::IsMatch($Text, '(?m)^ethernet[1-9][0-9]*\.present\s*=\s*"TRUE"\r?$')) {
        throw 'The COSMOHACK VM has an unexpected active virtual network adapter.'
    }
    if ((Get-SingleCosmoVmxLine -Text $Text -Key 'sata0:1.present').Groups[1].Value -cne 'TRUE' -or
        (Get-SingleCosmoVmxLine -Text $Text -Key 'sata0:1.deviceType').Groups[1].Value -cne 'cdrom-image') {
        throw 'The expected COSMOHACK CD drive is missing.'
    }
    $cdLine = Get-SingleCosmoVmxLine -Text $Text -Key 'sata0:1.fileName'
    $networkValue = $networkLine.Groups[1].Value
    $vnetLines = [regex]::Matches($Text, '(?m)^ethernet0\.vnet\s*=\s*"([^"\r\n]*)"\r?$')
    if ($networkValue -ceq 'custom' -and $vnetLines.Count -eq 1 -and
        $vnetLines[0].Groups[1].Value -ceq 'VMnet1' -and
        [string]::Equals($cdLine.Groups[1].Value, $DemoIso, [StringComparison]::OrdinalIgnoreCase)) {
        return Add-CosmoHostIsolationText -Text $Text
    }
    if ($networkValue -cne 'nat' -or $vnetLines.Count -ne 0 -or
        [regex]::IsMatch($Text, '(?m)^ethernet0\.vnet\s*=') -or
        -not [string]::Equals($cdLine.Groups[1].Value, $InstallIso, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'COSMOHACK network or CD settings differ from the expected pre-change state.'
    }

    $newline = if ($Text.Contains("`r`n")) { "`r`n" } else { "`n" }
    $networkEnding = if ($networkLine.Value.EndsWith("`r")) { "`r" } else { '' }
    $networkReplacement = 'ethernet0.connectionType = "custom"' + $newline +
        'ethernet0.vnet = "VMnet1"' + $networkEnding
    $updated = Replace-CosmoVmxMatch -Text $Text -Match $networkLine -Replacement $networkReplacement
    $cdLine = Get-SingleCosmoVmxLine -Text $updated -Key 'sata0:1.fileName'
    $cdEnding = if ($cdLine.Value.EndsWith("`r")) { "`r" } else { '' }
    $cdReplacement = 'sata0:1.fileName = "' + $DemoIso + '"' + $cdEnding
    $updated = Replace-CosmoVmxMatch -Text $updated -Match $cdLine -Replacement $cdReplacement
    if ((Get-SingleCosmoVmxLine -Text $updated -Key 'ethernet0.connectionType').Groups[1].Value -cne 'custom' -or
        (Get-SingleCosmoVmxLine -Text $updated -Key 'ethernet0.vnet').Groups[1].Value -cne 'VMnet1' -or
        (Get-SingleCosmoVmxLine -Text $updated -Key 'sata0:1.fileName').Groups[1].Value -cne $DemoIso) {
        throw 'COSMOHACK VMX transformation failed validation.'
    }
    return Add-CosmoHostIsolationText -Text $updated
}
