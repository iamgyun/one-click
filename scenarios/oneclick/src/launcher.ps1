$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$folder = Join-Path $root 'release'
$html = Join-Path $folder 'gamestart.html'
$exe = Join-Path $folder 'gamestart.exe'
$sources = @('Launcher.cs', 'PairingDialog.cs', 'AnswerClient.cs') | ForEach-Object { Join-Path $PSScriptRoot $_ }
$manifest = Join-Path $PSScriptRoot 'app.manifest'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (!(Test-Path -LiteralPath $csc -PathType Leaf)) { throw 'The x64 Windows .NET Framework C# compiler was not found.' }
if (!(Test-Path -LiteralPath $html -PathType Leaf) -or (Get-Item -LiteralPath $html).Length -eq 0) {
    throw "Build the standalone HTML first. Expected $html"
}

$version = '1.0.3537.50'
$sdk = Join-Path $root 'build\oneclick\sdk'
[void][IO.Directory]::CreateDirectory($sdk)
$pkg = Join-Path $sdk "webview2-$version.nupkg"
if (!(Test-Path -LiteralPath $pkg -PathType Leaf)) {
    $url = "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg"
    Invoke-WebRequest -Uri $url -OutFile $pkg -UseBasicParsing
}
$expected = '5EA526BBD728ADDA0DA4D31219267E96460494A427E4894C4E09D9F320F4B9AA'
if ((Get-FileHash -LiteralPath $pkg -Algorithm SHA256).Hash -ne $expected) { throw 'WebView2 package checksum mismatch.' }
Add-Type -AssemblyName System.IO.Compression.FileSystem
$archive = [IO.Compression.ZipFile]::OpenRead($pkg)
$libs = @('lib/net462/Microsoft.Web.WebView2.Core.dll','lib/net462/Microsoft.Web.WebView2.WinForms.dll','runtimes/win-x64/native/WebView2Loader.dll')
$icon = Join-Path $PSScriptRoot 'art\OneClick.ico'
$resources = @("/resource:$html,gamestart.html","/resource:$icon,OneClick.ico")
try {
    foreach ($name in ($libs + 'LICENSE.txt')) {
        $entry = $archive.GetEntry($name)
        $path = Join-Path $sdk $entry.Name
        $inputStream = $entry.Open()
        $buffer = New-Object System.IO.MemoryStream
        try {
            $inputStream.CopyTo($buffer)
            $bytes = $buffer.ToArray()
        } finally {
            $buffer.Dispose()
            $inputStream.Dispose()
        }
        if (!(Test-Path -LiteralPath $path -PathType Leaf)) { [IO.File]::WriteAllBytes($path, $bytes) }
        if (![Linq.Enumerable]::SequenceEqual([IO.File]::ReadAllBytes($path), $bytes)) { throw "SDK mismatch: $path" }
        $resources += "/resource:$path,$($entry.Name)"
        if ($name.StartsWith('lib/')) { $resources += "/reference:$path" }
    }
} finally { $archive.Dispose() }

Copy-Item -LiteralPath (Join-Path $sdk "LICENSE.txt") -Destination (Join-Path $folder "WebView2-LICENSE.txt") -Force
& $csc /nologo /target:winexe /platform:x64 /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Core.dll /reference:System.Web.Extensions.dll /reference:System.Net.Http.dll "/win32icon:$icon" "/win32manifest:$manifest" "/out:$exe" @resources @sources
if ($LASTEXITCODE -ne 0) { throw "C# compilation failed ($LASTEXITCODE)." }

# The check uses a separate WebView2 profile under build and never shows a window.
$checkFolder = Join-Path $root 'build\oneclick\launcher'
[void][System.IO.Directory]::CreateDirectory($checkFolder)
$previousTemp = $env:TEMP
$previousTmp = $env:TMP
try {
    $env:TEMP = $checkFolder
    $env:TMP = $checkFolder
    $test = Start-Process -FilePath $exe -ArgumentList '--check' -WindowStyle Hidden -PassThru
    if (!$test.WaitForExit(50000)) { throw 'WebView2 check timed out.' }
    $log = Join-Path $checkFolder 'OneClickCheck\check.log'
    if (Test-Path -LiteralPath $log) { Get-Content -LiteralPath $log -Encoding UTF8 }
    if ($test.ExitCode -ne 0) { throw "Launcher self-check failed ($($test.ExitCode))." }
} finally {
    $env:TEMP = $previousTemp
    $env:TMP = $previousTmp
}
Write-Output "Built and verified $exe"
