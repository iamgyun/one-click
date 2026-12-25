# Integration test on Windows loopback. It does not start a VMware guest.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$portProbe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$portProbe.Start()
$testPort = ([System.Net.IPEndPoint]$portProbe.LocalEndpoint).Port
$portProbe.Stop()

$serverScript = Join-Path $PSScriptRoot 'guest-demo.ps1'
$powerShellPath = (Get-Command powershell.exe).Source
$serverArgs = '-NoProfile -ExecutionPolicy Bypass -File "' + $serverScript + '" -BindAddress 127.0.0.1 -Port ' + $testPort
$serverProcess = Start-Process -FilePath $powerShellPath -ArgumentList $serverArgs -WindowStyle Hidden -PassThru
$baseUrl = "http://127.0.0.1:$testPort"

try {
  $health = $null
  for ($attempt = 0; $attempt -lt 50; $attempt++) {
    if ($serverProcess.HasExited) { throw 'Guest demo server exited before it was ready.' }
    try {
      $health = Invoke-WebRequest -Uri "$baseUrl/health" -UseBasicParsing -TimeoutSec 1
      break
    } catch {
      Start-Sleep -Milliseconds 100
    }
  }
  if ($null -eq $health) { throw 'Guest demo /health did not respond.' }
  if ($health.StatusCode -ne 200) { throw 'Guest demo /health returned an unexpected status.' }
  $healthJson = $health.Content | ConvertFrom-Json
  if ($healthJson.ready -ne $false) { throw 'Guest demo became ready before the screen was opened.' }

  $page = Invoke-WebRequest -Uri "$baseUrl/" -UseBasicParsing -TimeoutSec 2
  if ($page.StatusCode -ne 200 -or $page.Content -notmatch '회의록_예시' -or $page.Content -notmatch '실제 파일') {
    throw 'Guest demo page is missing the fixed sample content or safety notice.'
  }
  $health = Invoke-WebRequest -Uri "$baseUrl/health" -UseBasicParsing -TimeoutSec 2
  $healthJson = $health.Content | ConvertFrom-Json
  if ($healthJson.ready -ne $true) { throw 'Guest demo /health did not report ready=true after the screen opened.' }

  try {
    Invoke-WebRequest -Uri "$baseUrl/unknown" -UseBasicParsing -TimeoutSec 2 | Out-Null
    throw 'Unknown path was accepted.'
  } catch {
    $errorResponse = $_.Exception.Response
    if ($null -eq $errorResponse -or [int]$errorResponse.StatusCode -ne 404) { throw }
  }

  try {
    Invoke-WebRequest -Uri "$baseUrl/health" -Method Post -UseBasicParsing -TimeoutSec 2 | Out-Null
    throw 'POST was accepted.'
  } catch {
    $errorResponse = $_.Exception.Response
    if ($null -eq $errorResponse -or [int]$errorResponse.StatusCode -ne 405) { throw }
  }

  Write-Host 'Guest demo HTTP tests passed.'
} finally {
  if (-not $serverProcess.HasExited) {
    Stop-Process -Id $serverProcess.Id -Force
    $serverProcess.WaitForExit(5000) | Out-Null
  }
}
