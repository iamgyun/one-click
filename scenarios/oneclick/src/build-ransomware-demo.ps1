$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$source = Join-Path $PSScriptRoot 'RansomwareDemo.cs'
$report = Join-Path $root 'release\props\report.txt'
$output = Join-Path $root 'release\RansomwareDemo.exe'
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $compiler -PathType Leaf)) { throw 'The x64 .NET Framework compiler was not found.' }
if (!(Test-Path -LiteralPath $report -PathType Leaf)) { throw 'The fictional report.txt is missing.' }

& $compiler /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll "/resource:$report,OneClickReport" "/out:$output" $source
if ($LASTEXITCODE -ne 0) { throw "Demo compilation failed ($LASTEXITCODE)." }

# This mode exercises the in-memory XOR/recovery and never opens a window.
$process = Start-Process -FilePath $output -ArgumentList '--check' -WindowStyle Hidden -PassThru -Wait
if ($process.ExitCode -ne 0) { throw "Demo self-check failed ($($process.ExitCode))." }
$process = Start-Process -FilePath $output -ArgumentList '--check-layout' -WindowStyle Hidden -PassThru -Wait
if ($process.ExitCode -ne 0) { throw "Demo button layout check failed ($($process.ExitCode))." }
$checkDirectory = Join-Path $root 'build\oneclick\standalone-demo-check'
[void][IO.Directory]::CreateDirectory($checkDirectory)
$checkExe = Join-Path $checkDirectory 'RansomwareDemo.exe'
$checkReport = Join-Path $checkDirectory 'report.txt'
Copy-Item -LiteralPath $output -Destination $checkExe -Force
Copy-Item -LiteralPath $report -Destination $checkReport -Force
$before = (Get-FileHash -LiteralPath $checkReport -Algorithm SHA256).Hash
$process = Start-Process -FilePath $checkExe -ArgumentList '--check-prop' -WindowStyle Hidden -PassThru -Wait
if ($process.ExitCode -ne 0) { throw "Bundled report check failed ($($process.ExitCode))." }
if ((Get-FileHash -LiteralPath $checkReport -Algorithm SHA256).Hash -ne $before) { throw 'The demo report was changed during verification.' }
Write-Output "Built and verified $output"
