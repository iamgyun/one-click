$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$folder = Join-Path $root 'build\oneclick\client-tests'
[void][System.IO.Directory]::CreateDirectory($folder)
$exe = Join-Path $folder 'AnswerClientTests.exe'
$csc = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
& $csc /nologo /target:exe /platform:x64 /codepage:65001 /warnaserror+ /reference:System.Net.Http.dll /reference:System.Core.dll /reference:System.Web.Extensions.dll "/out:$exe" (Join-Path $PSScriptRoot 'AnswerClient.cs') (Join-Path $PSScriptRoot 'test_answer_client.cs')
if ($LASTEXITCODE -ne 0) { throw 'Failed to compile answer client tests.' }
& $exe
if ($LASTEXITCODE -ne 0) { throw 'Answer client tests failed.' }
