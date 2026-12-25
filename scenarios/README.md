# 통합 사고 대응 게임

시뮬레이션 구현: @harold820, @iamgyun. 디자인·웹 화면은 @HuminKang, 백엔드 주 담당은 @taehyeon-git입니다. 통합 미션은 아직 기획 단계이며, Windows 게스트의 준비 확인과 가상 파일 잠김을 보여 주는 최소 화면 `guest-demo.ps1`을 추가했습니다.

## 공통 목표와 흐름

참가자는 사고가 진행 중인 회사 PC를 조사하고 필요한 자료를 복구하는 역할을 맡습니다. 두 체험은 하나의 목표, 진행 표시와 결과를 공유합니다.

```mermaid
flowchart LR
    A[임무 브리핑] --> B[의심 징후 조사]
    B --> C[연습 입력 유출 발견]
    C --> D[가짜 파일 잠금 위기]
    D --> E[대응·복구 선택]
    E --> F[사건 정리·결과]
```

시작 미션 식별자는 `incident-response`로 제안합니다. 세부 이야기, 각 단계의 진입/완료 조건, 단서와 선택 이벤트는 [#9](https://github.com/taehyeon-git/one-click/issues/9)에서 확정합니다. 각 선택은 다음 장면, 피드백 또는 결과에 영향을 주도록 설계합니다.

## 입력 유출 단계

초기 주 담당: @harold820. [구현 이슈 #10](https://github.com/taehyeon-git/one-click/issues/10).

- 지정된 연습 입력창과 가짜 계정 문자열을 사용합니다.
- 참가자가 입력한 내용을 체험 앱의 관찰 패널에 표시합니다.
- 발견한 단서가 이어지는 파일 잠금 위기와 대응 판단에 연결됩니다.
- 체험 앱의 지정 입력창 이벤트만 사용하며, 시스템 전체 키보드 후킹이나 다른 앱의 입력 수집은 하지 않습니다.

## 파일 잠금·대응·복구 단계

초기 주 담당: @iamgyun. [구현 이슈 #11](https://github.com/taehyeon-git/one-click/issues/11).

- 가짜 문서 목록과 잠금/복구 상태를 사용합니다.
- 앞 단계에서 얻은 단서를 바탕으로 대응과 복구 방법을 선택합니다.
- 선택에 따라 피드백과 복구 결과가 달라집니다.
- 실제 파일 암호화·삭제 대신 체험 앱의 가짜 데이터 상태와 화면을 바꿉니다.

## 게임 연결과 결과

두 구현자는 [#14](https://github.com/taehyeon-git/one-click/issues/14)에서 공통 상태와 단계 전환을 연결합니다. 웹 UI와 결과 API는 각각 [#12](https://github.com/taehyeon-git/one-click/issues/12), [#13](https://github.com/taehyeon-git/one-click/issues/13)과 맞춥니다.

초기 MVP 결과는 실제 수집한 선택과 웹 설문 응답으로 계산합니다. VM 내부 행동을 자동 관측하거나 채점하지 않았다면 그렇게 표시하지 않습니다. 진행 이벤트를 추가할 때는 이벤트 계약과 관측 범위를 먼저 정의합니다.

## 콘텐츠 제작 규칙

- 문서와 계정은 가짜 데이터임을 표시합니다.
- 실제 비밀번호나 개인 문서를 입력하도록 요구하지 않습니다.
- 외부 에셋의 출처와 사용 조건을 기록합니다.
- 각 단계의 학습 목표, 선택, 설명, 초기 상태와 종료 조건을 함께 관리합니다.
- 제한 시간은 서버의 체험 수명을 기준으로 하고 재접속으로 늘어나지 않게 합니다.
- 종료·초기화 후 입력과 파일 상태가 다음 참가자에게 남지 않는지 검증합니다.

## Windows 11 게스트의 최소 데모 화면

`guest-demo.ps1`은 Windows 기본 PowerShell과 .NET TCP 리스너만 사용합니다. HTML에 고정된 예시 파일 이름 5개를 표시하고 버튼으로 **브라우저 메모리의 표시 상태만** 바꿉니다. 실제 파일 탐색·암호화·삭제·시스템 잠금은 하지 않습니다. 외부 웹 자산도 가져오지 않습니다.

### 지금 바탕화면에서 준비하기

호스트에 만든 `var/guest-demo.iso`의 볼륨 이름은 `ONECLICK_DEMO`입니다. VMware에서 **COSMOHACK VM의** CD/DVD를 이 ISO로 바꾼 뒤, 게스트 PowerShell에서 아래 명령으로 스크립트 하나만 복사합니다. Windows 설치 ISO로 다시 부팅할 필요가 없어졌는지 먼저 확인합니다.

```powershell
$disc = @(Get-Volume | Where-Object FileSystemLabel -eq 'ONECLICK_DEMO')
if ($disc.Count -ne 1 -or -not $disc[0].DriveLetter) { throw 'ONECLICK_DEMO CD/DVD를 확인하세요.' }
New-Item -ItemType Directory -Path C:\ONECLICK -Force | Out-Null
Copy-Item -LiteralPath "$($disc[0].DriveLetter):\guest-demo.ps1" -Destination C:\ONECLICK\guest-demo.ps1
$guestIps = @(Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -Like '192.168.91.*')
if ($guestIps.Count -ne 1) { throw 'VMnet1 IPv4를 확인하세요: ipconfig' }
$guestIp = $guestIps[0].IPAddress
$guestIp
```

위 명령은 현재 호스트 VMnet1(`192.168.91.1/24`)에 맞는 게스트 IP를 하나만 찾습니다. 표시된 IP가 Host-only 어댑터 주소인지 `ipconfig`로 확인하고, 같은 PowerShell 창에서 다음을 실행합니다. 이 창은 시연 중 열어 둡니다. Edge에서 초기 화면이 열린 뒤 호스트에서 `http://<표시된-IP>:8765/health`의 `ready`가 `true`인지 확인합니다.

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\ONECLICK\guest-demo.ps1 -BindAddress $guestIp -Port 8765 -OpenBrowser
```

초기 화면을 연 상태에서 Workstation에 `clean` 스냅샷을 만들고, **시험 체험을 마친 뒤** 복원했을 때 초기 화면과 `/health`가 다시 준비되는지 확인합니다. 현재 VM의 실제 IP와 스냅샷은 아직 검증되지 않았습니다.

게스트의 Host-only IPv4는 DHCP 예약이나 고정 주소로 유지합니다. 호스트 에이전트의 `VM_READY_URL`에도 확인한 `/health` 주소를 사용합니다. 화면 요청 전에는 `{"ready":false}`, 게스트 브라우저가 화면을 요청한 뒤에는 `{"ready":true}`입니다. 호스트에서 연결되지 않으면 게스트 Windows 방화벽에서 **VMnet1 호스트 IP만** TCP 8765에 접근하도록 허용합니다. 인터넷 연결용 어댑터나 전체 네트워크에 이 포트를 공개하지 않습니다.

`-OpenBrowser`는 게스트의 현재 사용자 데스크톱에서 Edge를 엽니다. 자동 시작하려면 게스트의 **작업 스케줄러**에서 `ONECLICK-GuestDemo` 작업을 만들고, 트리거를 *사용자 로그온 시*, 동작 프로그램을 `powershell.exe`, 인수를 위 명령의 `-NoProfile`부터 끝까지로 설정합니다. 작업 인수에는 `$guestIp` 변수 대신 확인한 **숫자 IP**를 적습니다. 브라우저가 화면에 보여야 하므로 *사용자가 로그온한 경우에만 실행*하도록 설정합니다. 작업과 로컬 계정 로그온, 화면 요청 후 `/health` 응답을 검증한 다음 `clean` 스냅샷을 만듭니다. 게스트가 로그인 화면에 머무르면 준비 확인은 성공하지 않습니다.

### `clean` 스냅샷 방식

- **전원이 켜진 메모리 스냅샷 권장:** 게스트에 로그인해 서버와 Edge의 초기 화면이 열린 상태에서 만듭니다. 복원 시 같은 화면이 돌아오는지 실제 Workstation 버전에서 확인합니다. 호스트 에이전트는 복원 후 VM이 이미 실행 중이면 `vmrun start`를 건너뜁니다. 가상 잠김 버튼을 누르기 전 상태를 저장해야 다음 참가자가 깨끗한 화면을 봅니다.
- **전원이 꺼진 스냅샷:** 에이전트가 복원 후 VM을 시작하지만 Windows 로그인 화면이 남을 수 있습니다. 로그온 시 자동 시작 작업은 **로그온 후에만** 실행됩니다. 별도의 게스트 로그온 자동화가 준비되지 않았다면 운영자가 직접 로그인해야 하며, 그 전에는 `/health`가 준비 완료를 반환하지 않아 새 사용권을 배정할 수 없습니다.

호스트에서 [COSMOHACK 전용 생성 도우미](../vm-agent/Create-CosmoCleanSnapshot.ps1)를 사용할 수 있습니다. 실제 게스트 IP를 지정하고, VNC 설정까지 마쳤다면 `-CheckVnc`를 붙입니다. `-WhatIf`는 암호를 묻거나 스냅샷을 만들지 않고 사전 조건만 확인합니다. 실제 실행은 로컬 vTPM 암호를 비표시 입력으로 받고, 기존 `clean`이 있으면 중단합니다. `vmrun -vp` 실행 중에는 암호가 호스트 프로세스 인수에 잠시 보일 수 있으므로 호스트 계정 접근을 제한합니다.

```powershell
.\vm-agent\Create-CosmoCleanSnapshot.ps1 -GuestIp 192.168.91.20 -CheckVnc -WhatIf
.\vm-agent\Create-CosmoCleanSnapshot.ps1 -GuestIp 192.168.91.20 -CheckVnc
```

위 IP는 예시입니다. `-CheckVnc`는 리스너를 소유한 프로세스가 대상 VM임을 확인하지 못하면 보수적으로 중단합니다. 스냅샷 이름이 `vmrun listSnapshots`에 보이는 것만으로 화면 복원이 성공했음을 증명하지는 않습니다. 시험 체험 뒤 초기 상태 복원을 직접 확인합니다. [Workstation Pro 17 안내서](https://internet-lab.ru/sites/internet-lab.ru/files/2024-09/workstation-pro-17-user-guide.pdf#page=133)는 전원이 켜진 VM 스냅샷에 메모리 상태가 포함된다고 설명합니다.

호스트에서 VMware를 사용하지 않고 HTTP 동작을 확인하는 Windows 테스트: `powershell.exe -NoProfile -ExecutionPolicy Bypass -File scenarios/test-guest-demo.ps1`. 테스트는 루프백 임시 포트에서 서버를 시작하고 종료합니다.
