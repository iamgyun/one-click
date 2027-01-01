$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$release = Join-Path $root 'release'
$output = Join-Path $root 'build\oneclick\desktop-ready'
[void][IO.Directory]::CreateDirectory($output)
$files = @(
    @{ Source = (Join-Path $release 'gamestart.exe'); Name = 'gamestart.exe' },
    @{ Source = (Join-Path $release 'RansomwareDemo.exe'); Name = 'RansomwareDemo.exe' },
    @{ Source = (Join-Path $release 'props\report.txt'); Name = 'report.txt' }
)
foreach ($file in $files) {
    if (!(Test-Path -LiteralPath $file.Source -PathType Leaf)) { throw "Missing $($file.Source)" }
    $target = Join-Path $output $file.Name
    Copy-Item -LiteralPath $file.Source -Destination $target -Force
    if ((Get-FileHash -LiteralPath $file.Source -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $target -Algorithm SHA256).Hash) {
        throw "Package copy mismatch: $($file.Name)"
    }
}
$demo = Join-Path $output 'RansomwareDemo.exe'
$prop = Join-Path $output 'report.txt'
$before = (Get-FileHash -LiteralPath $prop -Algorithm SHA256).Hash
$process = Start-Process -FilePath $demo -ArgumentList '--check-prop' -WindowStyle Hidden -PassThru -Wait
if ($process.ExitCode -ne 0) { throw "Packaged demo check failed ($($process.ExitCode))." }
if ((Get-FileHash -LiteralPath $prop -Algorithm SHA256).Hash -ne $before) { throw 'Packaged report changed.' }
Write-Output "Three desktop files are ready in $output"
