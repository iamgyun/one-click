# ONECLICK 로컬 시연 환경 설정

대상은 **Windows 11 VMware 체험 VM 1대 + Windows 호스트 + WSL2 Ubuntu 22.04**다. 이 문서는 로컬 통합 검증 순서다. 공개 도메인과 Ubuntu 서버 배포는 [infra/README.md](../infra/README.md)를 따른다. 로컬 웹 주소 `http://127.0.0.1:8080`은 외부에 공개되지 않는다.

```text
Windows 브라우저 ── localhost:8080 ── WSL2 Nginx ── FastAPI:8000 ── SQLite
                                                     │
                                                     ├─ Windows 호스트 에이전트:9000
                                                     └─ Windows 호스트 VNC:5903
Windows 호스트 VMnet1 192.168.91.1/24 ── Windows 11 체험 VM ── 게스트 화면:8765
```

## 로컬 검증 기록

아래 기록은 한 개발 환경에서 확인한 예시다. VM 경로와 게스트 DHCP 주소는 각 호스트에서 다시 확인한다.

| 항목 | 현재 상태 |
| --- | --- |
| VMware Workstation Pro 체험 VM | 호스트 Windows 11 Home 10.0.26300, VMware Workstation Pro 25.0.1. VMX의 `guestOS`는 `windows11-64`이며 경로는 `%USERPROFILE%\Virtual Machines\COSMOHACK-Win11-Demo\COSMOHACK-Win11-Demo.vmx` 형태다. 게스트 Windows 바탕화면과 Edge의 ONECLICK 초기 화면을 직접 확인함 |
| 호스트 VMnet1 | `192.168.91.1/24`와 VMware DHCP 서비스 실행 확인. 체험 VM 첫 어댑터는 `custom` / `VMnet1`이다. 게스트 DHCP 주소는 실행할 때 확인한다. 호스트에서 게스트 `8765/health` HTTP 200과 `{"ready":true}` 확인 |
| WSL2 | `Ubuntu-22.04` 실행 중, `.wslconfig`의 `networkingMode=mirrored` 확인. 작업 사본 `~/cosmohack/one-click` 존재 |
| 로컬 웹 | WSL의 가상환경·프론트엔드 빌드·Nginx 설정·SQLite 파일 존재. `127.0.0.1:8000`과 `:8080` 수신 중이며 로컬 Nginx smoke test 통과. Windows에서 `http://127.0.0.1:8080/`와 `/api/availability`가 HTTP 200으로 응답 |
| VM 사용 가능 여부 | 올바른 VM 암호를 로컬 창에 입력한 뒤 호스트 에이전트 사전 검사 통과. API 시작 시 `RESETTING` → `READY`, 종료·재종료 후에도 `READY`, `available: true` 확인 |
| Windows ↔ WSL2 loopback | WSL에서 인증된 호스트 에이전트 `127.0.0.1:9000/internal/health`를 조회해 `vm_running`, `vnc_ready`, `app_ready`, `vm_ready`가 모두 참임을 확인 |
| VNC 5903 | 다른 연구 VM의 포트·비밀과 분리했다. 실행 중인 COSMOHACK VM의 `vmware-vmx.exe`가 `127.0.0.1:5903`에서 수신함을 PID와 고정 VM 로그로 확인. WSL RFB와 로컬 브라우저 noVNC에서 화면·마우스 입력 확인 |
| 호스트 연동 | COSMOHACK VMX에서 복사·붙여넣기, 드래그 앤 드롭, HGFS 비활성화 설정 네 개를 각각 한 번씩 확인했고 공유 폴더 항목은 0개다. ISO로 게스트 데모를 복사·실행했으며 VMware 설정 UI의 격리 옵션 확인은 남아 있다 |
| 로컬 비밀 | VNC 암호와 호스트 토큰을 Windows DPAPI 저장소에서 WSL `var/local-secrets`로 전달했다. WSL 디렉터리 `0700`, 두 파일 `0600` 확인. API와 에이전트의 인증 연결 확인 |
| 게스트 데모·스냅샷 | `guest-demo.iso`의 스크립트를 게스트 `C:\oneclick`에 복사해 실행함. 예시 파일 5개의 초기 ‘열기 가능’ 표시와 `8765/health` 준비 응답 확인. 전원 켠 상태의 `clean` 스냅샷을 만든 뒤 수동 복원과 브라우저 종료 후 자동 복원을 확인. 재입장 시 예시 파일 5개가 다시 ‘열기 가능’ |

게스트 IP, VNC 리스너 소유 VM, `clean` 수동·자동 복원까지 확인했다. 다른 연구 VM의 VNC 설정과 암호는 사용하지 않는다. 공개 연결은 별도로 검증한다.

## 1. Windows 11 초기 설정

1. VMware의 `COSMOHACK-Win11-Demo` 콘솔에서 설치를 끝내고 바탕화면을 확인한다. 회사/학교 계정 화면에서는 **로그인 옵션 → 도메인 대신 가입**을 선택하면 Microsoft 계정 없이 로컬 계정으로 진행할 수 있다. 로컬 사용자 이름과 필요한 암호는 게스트 안에서 직접 설정한다.
2. 바탕화면에서 `winver`와 `ipconfig`를 확인한다. 설치가 실제 가상 디스크에서 재부팅되는지 확인하기 전에는 완료로 기록하지 않는다.
3. VM을 정상 종료한 뒤 저장소 루트에서 **Windows PowerShell 5.1 (`powershell.exe`)**로 [COSMOHACK 전용 VMnet1·ISO 도우미](../vm-agent/Configure-CosmoVmnet1AndDemoIso.ps1)를 `-WhatIf`로 확인하고 실행한다. 이 도우미는 첫 어댑터를 **Custom: VMnet1 (Host-only)**로 바꾸고 검증된 게스트 데모 ISO를 CD에 연결한다. 기존 공유 폴더 설정이 있으면 중단하며, 호스트와 게스트 사이의 복사·붙여넣기, 드래그 앤 드롭, HGFS 공유를 명시적으로 끈다. VMware 설정 화면에서도 연결 대상과 `Options > Guest Isolation`, `Shared Folders`를 확인한다. 공개 사이트에 접속해야 할 때만 별도 NAT 어댑터를 추가한다. VMnet1 하나만으로는 인터넷에 나갈 수 없다.

   ```powershell
   powershell.exe -NoProfile -File .\vm-agent\Configure-CosmoVmnet1AndDemoIso.ps1 -WhatIf
   powershell.exe -NoProfile -File .\vm-agent\Configure-CosmoVmnet1AndDemoIso.ps1
   ```
4. 다시 켜서 게스트의 VMnet1 IPv4를 확인한다. `192.168.91.x/24`를 기대하되 실제 값을 사용한다. 이후 주소가 바뀌지 않도록 DHCP 예약 또는 사용하지 않는 고정 IP를 정한다. `192.168.91.20`은 문서의 예시일 뿐이다.

VM 설정 화면과 로컬 계정/암호 입력은 사용자가 직접 처리한다. VMX 또는 vTPM 암호를 채팅이나 저장소에 적지 않는다.

## 2. 게스트 데모 화면과 준비 확인

1. `scenarios/guest-demo.ps1`만 게스트의 `C:\ONECLICK\guest-demo.ps1`로 복사한다. 현재 호스트에 전달용 `var/guest-demo.iso`가 준비돼 있다. 위 도우미가 **Windows 설치 ISO를 더 이상 사용하지 않을 때** 이를 호스트의 `%LOCALAPPDATA%\ONECLICK\Media`에 복사해 해당 VM `CD/DVD`에 연결한다. 게스트 CD 드라이브의 `guest-demo.ps1`을 `C:\ONECLICK`으로 복사한다. ISO를 사용하므로 공유 폴더나 호스트 클립보드 연결은 필요 없다.
2. 게스트 PowerShell에서 **확인한 게스트 IP**를 넣어 실행한다.

   ```powershell
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\ONECLICK\guest-demo.ps1 -BindAddress <게스트-VMnet1-IP> -Port 8765 -OpenBrowser
   ```

3. 게스트 Edge에서 화면이 열렸는지 확인한다. Windows 호스트에서는 `http://<게스트-VMnet1-IP>:8765/health`를 확인한다. 화면 요청 전 `ready:false`, 화면을 연 뒤 `ready:true`가 되어야 한다.
4. 호스트에서 접근이 막히면 게스트 방화벽의 TCP 8765 허용 범위를 **호스트 VMnet1 주소 `192.168.91.1`만**으로 제한해 확인한다. 방화벽 전체를 끄거나 NAT 쪽에 8765를 공개하지 않는다.
5. 로그온 때 화면을 띄워야 한다면 [시나리오 설명](../scenarios/README.md)의 작업 스케줄러 절차를 적용한다. 로그인한 화면과 `ready:true`를 확인한다. 현재 VM은 초기 화면이 열린 상태에서 Workstation으로 전원 켠 메모리 스냅샷 `clean`을 만들었다. 가짜 잠김 화면 뒤 수동 복원해 예시 파일 5개가 다시 ‘열기 가능’이고 `/health`가 `ready:true`임을 확인했다. [스냅샷 도우미](../vm-agent/Create-CosmoCleanSnapshot.ps1)의 `-CheckVnc -WhatIf` 사전 검사도 통과했으나, 이미 `clean`이 있으므로 도우미로 다시 생성하지 않는다.

   ```powershell
   $guestIp = Read-Host '게스트 VMnet1 IP'
   .\vm-agent\Create-CosmoCleanSnapshot.ps1 -GuestIp $guestIp -CheckVnc -WhatIf
   ```

## 3. COSMOHACK 전용 VNC 5903

5902는 다른 연구 VM이 사용 중이다. COSMOHACK VM에는 [전용 VNC 설정 도우미](../vm-agent/Enable-CosmoLocalVnc.ps1)로 **5903**을 설정한다. VM을 완전히 종료한 뒤 Windows 호스트의 이 저장소 루트에서 먼저 사전 점검을 실행한다.

```powershell
.\vm-agent\Enable-CosmoLocalVnc.ps1 -WhatIf
```

문제가 없으면 같은 도우미를 `-WhatIf` 없이 실행하고 로컬 확인 창에 응답한다. 도우미는 해당 VMX의 백업과 전용 VNC 비밀을 Git·OneDrive 밖의 호스트 사용자 저장소에 둔다. 이 호스트에서는 설정과 백업을 완료했다. 실행 중인 COSMOHACK VM의 `127.0.0.1:5903` 리스너와 WSL의 RFB 연결, 게스트 `8765/health`의 `ready:true`를 확인했다. Workstation에서 `clean`을 만들고 가짜 잠김 화면 뒤 수동 복원해 초기 화면을 재현했다. 암호를 채팅·저장소·로그에 기록하지 않는다.

## 4. Windows 호스트 에이전트 9000

1. [에이전트 설명](../vm-agent/README.md)에 따라 게스트 `8765/health`와 `clean` 스냅샷을 먼저 확인한다. VNC 설정 도우미가 전용 암호를 만든 다음 Windows 사용자 PowerShell에서 [비밀 동기화 도우미](../vm-agent/Sync-CosmoLocalSecrets.ps1)를 `-WhatIf`로 사전 확인하고 실행한다.

   ```powershell
   & .\vm-agent\Sync-CosmoLocalSecrets.ps1 -WhatIf
   & .\vm-agent\Sync-CosmoLocalSecrets.ps1
   ```

   동기화 도우미는 호스트 에이전트 토큰이 없으면 생성하고, 호스트 DPAPI 저장소와 WSL `~/cosmohack/one-click/var/local-secrets/`에 필요한 비밀을 준비한다. 실제 비밀 값은 Git·채팅에 넣지 않는다. 이 호스트에서는 동기화와 WSL 권한 확인을 완료했다.
2. Windows 호스트의 저장소 루트에서 [실행 도우미](../vm-agent/Run-CosmoHostAgent.ps1)에 **실제 게스트 VMnet1 IP**를 넘긴다. DHCP 주소가 달라지면 새 주소로 바꾼다.

   ```powershell
   $guestIp = Read-Host '게스트 VMnet1 IP'
   .\vm-agent\Run-CosmoHostAgent.ps1 -GuestIp $guestIp
   ```

   VMware Tools 설치 후 별도 `clean-tools` 스냅샷을 만든 환경에서는 `-SnapshotName clean-tools`를 추가한다. 기본값은 기존 `clean`이다.

   도우미는 고정 COSMOHACK VMX, 선택한 `VM_SNAPSHOT_NAME`, `VM_READY_URL=http://<게스트-IP>:8765/health`, `HOST_AGENT_BIND=127.0.0.1`, `HOST_AGENT_PORT=9000`, `VNC_HOST=127.0.0.1`, `VNC_PORT=5903`을 설정한다. 호스트 토큰은 로컬 DPAPI 파일에서 읽고, vTPM 암호는 **호스트 화면의 비표시 입력창**으로만 받는다. 암호를 인수나 채팅에 전달하지 않는다. VMware `vmrun -vp`가 동작하는 짧은 동안 암호가 호스트의 프로세스 인수에 나타날 수 있으므로 호스트 계정 접근을 제한한다.
3. 인증된 `GET http://127.0.0.1:9000/internal/health`가 `vm_running`, `vnc_ready`, `app_ready`, `vm_ready`를 예상대로 구분하는지 확인한다. 인증 토큰 없이 요청하면 거부되어야 한다. 현재 실제 에이전트가 네 준비 항목을 모두 참으로 반환하는 것을 확인했다.

호스트 에이전트와 게스트 화면이 준비되면 WSL API를 재시작한다. API는 시작 시 에이전트에 설정한 스냅샷 복원을 요청한 뒤 성공했을 때만 VM을 `READY`로 전환한다. 준비 전 API를 켜 두어 `ERROR`가 된 상태는 서비스 재시작으로 초기 검사를 다시 진행한다.

에이전트가 관리할 VM은 고정된 한 대다. `clean` 복원은 기존 체험 상태를 지우므로, 스냅샷을 확인하고 테스트 체험이 끝난 뒤에만 검증한다.

## 5. WSL2 로컬 웹·DB 연결

현재 설치와 smoke test는 끝났으므로, 서비스를 다시 시작하거나 새 작업 사본을 준비할 때 아래 순서를 사용한다. 모두 WSL Ubuntu의 `~/cosmohack/one-click`에서 실행한다.

```bash
cd ~/cosmohack/one-click
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt
cd frontend && npm ci && npm run build && cd ..
python3 infra/scripts/prepare-local-nginx.py
```

비밀 동기화 도우미를 먼저 마친 뒤 첫 번째 WSL 터미널에서 API를 실행한다. `run-local-api.py`는 WSL 네이티브 사본의 `var/local-secrets/{host-agent.token,vnc-password}`를 읽어 프로세스에 주입하고, 호스트 에이전트 `127.0.0.1:9000`과 VNC `127.0.0.1:5903`을 사용한다. 비밀 값을 명령 인수·Git 파일·`VITE_*` 변수에 넣지 않는다. VM 설정 전 화면 확인만 할 때는 `python3 infra/scripts/run-local-api.py --preview`를 명시해서 실행할 수 있다. 이 모드에서는 VM 시작이 비활성화된다. 두 번째 터미널에서 Nginx를 실행한다.

```bash
cd ~/cosmohack/one-click
python3 infra/scripts/run-local-api.py
```

```bash
cd ~/cosmohack/one-click
/usr/sbin/nginx -c "$PWD/var/local-nginx/nginx.conf" -g 'daemon off;'
```

`run-local-api.py`는 FastAPI를 WSL `127.0.0.1:8000`에서, 로컬 Nginx는 `127.0.0.1:8080`에서 수신시킨다. 메인 SQLite는 WSL 네이티브 `var/oneclick.sqlite3`에 저장되며 익명 세션·VM 사용권·체험·복원 상태를 담는다. Windows 호스트 에이전트는 `%LOCALAPPDATA%\ONECLICK\host-agent.sqlite3`에 작업 상태를 별도로 기록한다. 게스트의 가짜 파일 잠김 표시는 브라우저 메모리에만 있고 설문·점수 계산은 아직 구현 전이다. `prepare-local-nginx.py`가 만든 내부 인증 토큰은 `var/local-nginx` 안에만 둔다. 로컬 브라우저의 noVNC 연결과 종료 뒤 자동 복원까지 확인했다.

Linux의 `websockify` 자식은 API 프로세스 종료 시 함께 종료되도록 설정했다. 로컬에서 API 종료 뒤 6080이 닫히고, 재시작 후 `RESETTING`에서 `READY`로 돌아와 noVNC 연결과 체험 종료가 다시 동작하는 것을 확인했다. 이전 버전에서 6080이 남아 새 API가 `ERROR`가 되면 `ss -lntp`와 프로세스 정보를 확인한다. **이 앱의 이전 `websockify`가 6080→5903을 수신하는 고아 프로세스인지 정확히 확인한 뒤에만** 해당 프로세스를 종료하고 API를 다시 시작한다. 다른 VM의 중계 프로세스는 건드리지 않는다.

## 6. 통합 확인

```bash
cd ~/cosmohack/one-click
.venv/bin/python infra/scripts/smoke-local.py
```

1. Windows 호스트에서 `http://127.0.0.1:8080/`를 열고 `/api/availability`가 `READY`로 바뀌는지 확인한다. `ERROR`이면 시작 버튼을 억지로 활성화하지 않고 에이전트·VNC·게스트 `8765/health` 순서로 확인한다.
2. 참가자 브라우저에서 시작해 VM 화면의 마우스·키보드가 동작하는지 확인한다. 다른 브라우저의 동시 시작과 비인증 WebSocket은 거부되어야 한다.
3. 종료 후 실제 VNC/WebSocket 연결이 끊기고 `clean` 스냅샷으로 돌아온 뒤에만 다음 참가자가 시작할 수 있는지 확인한다. 로컬 브라우저에서 종료 → 복원 → 재입장 초기 표시 → 재종료를 확인했다. 다른 브라우저의 동시 접속과 만료 동작은 [시연 체크리스트](demo-checklist.md)의 남은 항목이다.

로컬 검증의 8080/8000/5903/9000/8765를 공인망에 열지 않는다. 공개 배포에서는 [infra 배포 절차](../infra/README.md)의 HTTPS, 사설망 및 서버 접근 제한을 별도로 적용한다.
