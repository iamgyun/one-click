# ONECLICK guest-only demonstration. It never opens or changes participant files.
param(
  [Parameter(Mandatory = $true)]
  [string]$BindAddress,
  [ValidateRange(1024, 65535)]
  [int]$Port = 8765,
  [switch]$OpenBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
  $listenIp = [System.Net.IPAddress]::Parse($BindAddress)
} catch {
  throw 'BindAddress must be an IPv4 address on the guest private network.'
}
if ($listenIp.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) {
  throw 'BindAddress must be IPv4.'
}
$ipBytes = $listenIp.GetAddressBytes()
$isPrivate = (
  $ipBytes[0] -eq 127 -or
  $ipBytes[0] -eq 10 -or
  ($ipBytes[0] -eq 172 -and $ipBytes[1] -ge 16 -and $ipBytes[1] -le 31) -or
  ($ipBytes[0] -eq 192 -and $ipBytes[1] -eq 168)
)
if (-not $isPrivate) {
  throw 'BindAddress must be loopback or an RFC1918 private IPv4 address.'
}

$demoPage = @'
<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ONECLICK 가상 파일 잠김 체험</title>
  <style>
    :root { color-scheme: dark; font-family: "Malgun Gothic", Arial, sans-serif; }
    body { margin: 0; background: #071827; color: #f4faff; }
    main { max-width: 900px; margin: 0 auto; padding: 52px 28px; }
    h1 { margin: 0 0 10px; font-size: 42px; }
    .intro { color: #b9d0e2; font-size: 18px; line-height: 1.6; }
    .notice { margin: 30px 0; padding: 18px 22px; background: #10304a; border-left: 4px solid #5be2d0; line-height: 1.5; }
    .files { list-style: none; padding: 0; margin: 20px 0 30px; }
    .files li { display: flex; justify-content: space-between; gap: 16px; padding: 16px 18px; border: 1px solid #315771; border-radius: 10px; margin-bottom: 10px; background: #102b42; }
    .state { color: #5be2d0; white-space: nowrap; }
    .state.locked { color: #ff9d92; }
    button { background: #5be2d0; color: #071827; border: 0; border-radius: 8px; padding: 14px 20px; font: inherit; font-weight: 700; cursor: pointer; }
    button:focus-visible { outline: 3px solid white; outline-offset: 3px; }
    .footnote { color: #9dbbd0; font-size: 15px; margin-top: 32px; }
  </style>
</head>
<body>
  <main>
    <h1>ONECLICK</h1>
    <p class="intro">가상의 파일 잠김 상황을 보고 초기 대응을 연습하는 교육용 화면입니다.</p>
    <div id="notice" class="notice" role="status" aria-live="polite">아래 이름은 예시 데이터입니다. 버튼을 누르면 화면 표시만 바뀝니다.</div>
    <ul class="files" aria-label="가상 문서 목록">
      <li><span>회의록_예시.txt</span><span class="state">열기 가능</span></li>
      <li><span>예산표_예시.xlsx</span><span class="state">열기 가능</span></li>
      <li><span>발표안_예시.pptx</span><span class="state">열기 가능</span></li>
      <li><span>사진목록_예시.csv</span><span class="state">열기 가능</span></li>
      <li><span>복구안내_예시.pdf</span><span class="state">열기 가능</span></li>
    </ul>
    <button id="toggle" type="button">가상 잠김 화면 보기</button>
    <p class="footnote">실제 파일을 읽거나 수정하지 않습니다. 화면 상태는 이 브라우저의 메모리에만 있습니다.</p>
  </main>
  <script>
    const button = document.getElementById('toggle');
    const notice = document.getElementById('notice');
    const states = document.querySelectorAll('.state');
    let locked = false;
    button.addEventListener('click', () => {
      locked = !locked;
      for (const state of states) {
        state.textContent = locked ? '가상 잠김' : '열기 가능';
        state.classList.toggle('locked', locked);
      }
      notice.textContent = locked
        ? '가상 사고 발생: 네트워크 격리와 담당자 신고를 먼저 생각해 보세요.'
        : '아래 이름은 예시 데이터입니다. 버튼을 누르면 화면 표시만 바뀝니다.';
      button.textContent = locked ? '처음 화면으로' : '가상 잠김 화면 보기';
    });
  </script>
</body>
</html>
'@
$uiOpened = $false

function Send-DemoResponse {
  param(
    [System.Net.Sockets.NetworkStream]$ResponseStream,
    [int]$StatusCode,
    [string]$StatusText,
    [string]$ContentType,
    [string]$Body
  )
  $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($Body)
  $headers = "HTTP/1.1 $StatusCode $StatusText`r`n" +
    "Content-Type: $ContentType`r`n" +
    "Content-Length: $($bodyBytes.Length)`r`n" +
    "Cache-Control: no-store`r`n" +
    "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'`r`n" +
    "X-Content-Type-Options: nosniff`r`n" +
    "Connection: close`r`n`r`n"
  $headerBytes = [System.Text.Encoding]::ASCII.GetBytes($headers)
  $ResponseStream.Write($headerBytes, 0, $headerBytes.Length)
  $ResponseStream.Write($bodyBytes, 0, $bodyBytes.Length)
  $ResponseStream.Flush()
}

$tcpListener = [System.Net.Sockets.TcpListener]::new($listenIp, $Port)
$tcpListener.Start()
Write-Host "ONECLICK guest demo listening on http://$BindAddress`:$Port/"
if ($OpenBrowser) {
  try {
    Start-Process -FilePath 'msedge.exe' -ArgumentList "http://$BindAddress`:$Port/" -WindowStyle Maximized | Out-Null
  } catch {
    Write-Warning 'Could not open Edge. Open the demo URL in the guest browser manually.'
  }
}
try {
  while ($true) {
    $tcpClient = $tcpListener.AcceptTcpClient()
    $tcpClient.ReceiveTimeout = 2000
    $tcpClient.SendTimeout = 2000
    $requestReader = $null
    try {
      $clientStream = $tcpClient.GetStream()
      $requestReader = [System.IO.StreamReader]::new($clientStream, [System.Text.Encoding]::ASCII, $false, 1024, $true)
      $requestLine = $requestReader.ReadLine()
      if ($null -eq $requestLine -or $requestLine.Length -gt 2048) { continue }
      $headerCount = 0
      do {
        $headerLine = $requestReader.ReadLine()
        $headerCount++
      } while ($null -ne $headerLine -and $headerLine.Length -gt 0 -and $headerCount -lt 32)
      if ($headerCount -ge 32) {
        Send-DemoResponse $clientStream 431 'Request Header Fields Too Large' 'text/plain; charset=utf-8' 'Too many headers'
        continue
      }
      $requestParts = $requestLine -split '\s+'
      if ($requestParts.Count -lt 3) {
        Send-DemoResponse $clientStream 400 'Bad Request' 'text/plain; charset=utf-8' 'Bad request'
        continue
      }
      $requestMethod = $requestParts[0]
      $requestPath = ($requestParts[1] -split '\?')[0]
      if ($requestMethod -ne 'GET') {
        Send-DemoResponse $clientStream 405 'Method Not Allowed' 'text/plain; charset=utf-8' 'GET only'
      } elseif ($requestPath -eq '/health') {
        $healthBody = if ($uiOpened) { '{"ready":true}' } else { '{"ready":false}' }
        Send-DemoResponse $clientStream 200 'OK' 'application/json; charset=utf-8' $healthBody
      } elseif ($requestPath -eq '/') {
        Send-DemoResponse $clientStream 200 'OK' 'text/html; charset=utf-8' $demoPage
        $clientIp = ([System.Net.IPEndPoint]$tcpClient.Client.RemoteEndPoint).Address
        if ($clientIp.Equals($listenIp) -or [System.Net.IPAddress]::IsLoopback($clientIp)) {
          $uiOpened = $true
        }
      } else {
        Send-DemoResponse $clientStream 404 'Not Found' 'text/plain; charset=utf-8' 'Not found'
      }
    } catch {
      # A malformed or disconnected local client does not stop the demo server.
    } finally {
      if ($null -ne $requestReader) { $requestReader.Dispose() }
      $tcpClient.Close()
    }
  }
} finally {
  $tcpListener.Stop()
}
