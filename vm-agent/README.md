# VMware 호스트 에이전트

주 담당: @harold820. 백엔드 계약은 @taehyeon-git과 맞추고 VM 준비는 @iamgyun과 협업합니다. 에이전트는 체험 VM 내부가 아니라 **VMware를 실행하는 호스트 PC**에서 실행합니다. `agent.py`에 고정 VM 상태 조회와 초기화 API를 구현했습니다. 실제 VMware 연결은 호스트 환경에서 검증해야 합니다. [담당 이슈](../docs/team-plan.md)를 기준으로 진행합니다.

## 구현 범위

- 서버 전용 인증 토큰 검증.
- 고정된 VM의 상태 조회.
- 작업 ID별 중복 초기화 방지.
- 정지 → clean 복원 → 시작 → 준비 확인.
- 작업 타임아웃과 실패 상태 반환.

## 고정 설정

- `VMRUN_PATH`: 설치된 vmrun 실행 파일.
- `VMX_PATH`: 체험용 demo-01의 VM 설정 파일.
- `VM_SNAPSHOT_NAME`: 검증된 clean 스냅샷.

요청 본문에서 VM 경로, 실행 명령, 스냅샷 이름을 받지 않습니다. Python에서 실행할 경우 인자 배열과 `shell=False`를 사용하고 종료 코드와 타임아웃을 확인합니다.

Workstation Pro에서 사용하는 명령 형태는 다음과 같습니다. 이 예시는 구현 설명이며 자동 실행되지 않습니다. 실제 경로와 설치 버전의 지원 여부를 먼저 확인하세요.

```text
vmrun -T ws revertToSnapshot <고정된-vmx-경로> clean
vmrun -T ws start <고정된-vmx-경로> nogui
```

복원 전에 대상 VM이 정지됐는지 확인하고, 복원 후에는 별도로 시작합니다. 기존 참가자의 변경사항은 복원 과정에서 폐기됩니다. 초기화 중이거나 실패한 VM은 새 참가자에게 배정하지 않습니다.

VM의 전원 상태, VNC 연결 가능 상태, 체험 앱 준비 상태를 구분합니다. 준비 확인 방법과 호스트 실행 계정은 실제 환경에서 검증한 뒤 이 문서에 기록합니다. VM 암호화 등 추가 인증이 필요한 환경은 해당 제품의 지원된 인증 방식으로 처리합니다.

API 규격은 [내부 관리 API](../docs/api.md)를 따릅니다. VM 파일과 스냅샷은 호스트에 보관하고 GitHub에 올리지 않습니다.

## 실행 설정

Python 3.10 이상을 사용합니다. `agent.py`는 외부 Python 패키지를 요구하지 않으며 `.env` 파일을 자동으로 읽지 않습니다. 실행 프로세스의 환경 변수로 아래 값을 전달합니다.

| 변수 | 용도 |
| --- | --- |
| `HOST_AGENT_TOKEN` | 백엔드와 공유하는 24자 이상 임의 토큰. 응답·로그에 기록하지 않음 |
| `VMRUN_PATH` | 호스트에 설치된 `vmrun.exe`의 절대 경로 |
| `VMX_PATH` | 이 에이전트가 관리할 단일 `.vmx`의 절대 경로 |
| `VM_SNAPSHOT_NAME` | 이미 생성·검증한 초기 스냅샷 이름 |
| `VM_ENCRYPTION_PASSWORD` | vTPM 등으로 암호화된 VM의 `vmrun -vp` 암호. 필요한 경우에만 호스트 환경에 설정 |
| `VM_READY_URL` | 게스트 체험 앱의 내부 HTTP 준비 URL. JSON `{"ready":true}` 반환 필요 |
| `HOST_AGENT_BIND` | 수신 IP. 기본값 `127.0.0.1`; 원격 연결 시 호스트의 Tailscale IP 지정 |
| `HOST_AGENT_PORT` | 수신 포트. 기본값 `9000` |
| `VNC_PORT` | COSMOHACK 전용 호스트 VNC 포트. 기본값 `5903`; 로컬 `netstat`에서 LISTENING 여부를 읽음 |
| `HOST_AGENT_DB_PATH` | 작업 ID 기록용 SQLite 파일. 기본값 저장소 `var/host-agent.sqlite3` |

Windows 호스트에서 환경을 설정한 뒤 `py vm-agent/agent.py`로 실행합니다. 에이전트는 전역 주소(`0.0.0.0`)나 공인 IP에 바인딩하지 않습니다. 원격 배치에서는 Tailscale 등 사설망 주소로 바인딩하고 백엔드에서만 9000번 포트에 접근하도록 제한합니다. `.env`나 VM 파일은 커밋하지 않습니다.

시작할 때 고정 VMX를 `vmrun listSnapshots`로 읽어 암호 접근과 `clean` 스냅샷을 확인합니다. 이 확인에 실패하면 9000번 포트를 열지 않고 고정 오류 코드 `HOST_AGENT_PREFLIGHT_FAILED`로 종료합니다. 이 경우 호스트에서 VM 암호와 스냅샷을 확인한 뒤 다시 실행합니다. `vmrun` 출력과 명령 인수는 오류에 포함하지 않습니다.

암호화된 VM은 `vmrun`이 `-vp` 옵션을 요구할 수 있습니다. 이 경우 `VM_ENCRYPTION_PASSWORD`를 **호스트의 비밀 환경 변수**로만 설정하고 채팅·저장소·로그에 넣지 않습니다. `vmrun`이 암호를 명령행 인자로 받는 동안에는 호스트의 프로세스 목록에 노출될 수 있으므로 호스트 계정 접근을 제한해야 합니다.

## COSMOHACK 전용 로컬 VNC 준비

체험 VM의 첫 어댑터, 데모 ISO, 호스트 연동 차단은 [Configure-CosmoVmnet1AndDemoIso.ps1](./Configure-CosmoVmnet1AndDemoIso.ps1)로 설정합니다. 이 도우미는 전원이 꺼진 고정 COSMOHACK VM만 수정하며 `isolation.tools.copy/paste/dnd/hgfs.disable = "TRUE"`를 명시합니다. 공유 폴더 항목이나 충돌하는 격리 설정이 이미 있으면 중단합니다. ISO는 CD로 전달되므로 공유 폴더와 클립보드가 필요하지 않습니다. 전체 순서는 [로컬 설정 절차](../docs/local-setup.md)를 따릅니다.

Windows VMware 호스트에서 [Enable-CosmoLocalVnc.ps1](./Enable-CosmoLocalVnc.ps1)을 **검토 후 수동 실행**합니다. 이 도우미의 대상은 현재 Windows 사용자 프로필 아래 `Virtual Machines\COSMOHACK-Win11-Demo\COSMOHACK-Win11-Demo.vmx` 하나로 고정되어 있습니다. VM을 완전히 종료하고 `-WhatIf`로 경로를 먼저 확인한 다음, 관리자 PowerShell이 아닌 **해당 VM을 실행하는 사용자 계정**에서 실행합니다. 스크립트는 확인을 요구하며, `-Confirm:$false`를 쓰지 않는 편이 안전합니다.

도우미는 `vmrun list`, 읽을 수 있는 `vmware-vmx.exe` 명령행, 대상 디렉터리의 잠금·일시 중단 파일을 확인합니다. 다른 연구 VM의 명령행이 읽히지 않더라도 해당 VM을 건드리거나 종료하지 않습니다. 기존 VNC 설정이나 전용 포트 `127.0.0.1:5903` 점유가 있으면 중단합니다. 사용자가 승인하면 원본 VMX를 백업하고, 암호학적 난수로 VNC용 8바이트 암호를 만든 뒤 **loopback에만** VNC를 설정합니다. DPAPI `CurrentUser`로 보호된 암호 파일과 백업은 `%LOCALAPPDATA%\ONECLICK\VncSecrets`에 저장하며, 해당 폴더·파일과 암호가 평문으로 들어가는 VMX의 ACL을 실행 사용자와 SYSTEM으로 제한합니다. 암호는 콘솔에 표시하지 않습니다. 백업 및 비밀 파일과 VMX는 Git에 넣지 않습니다.

호스트 에이전트의 준비 확인은 5903 리스너가 `127.0.0.1`에 하나만 있고 그 PID가 **고정 COSMOHACK VMX를 실행하는 `vmware-vmx.exe`**인지 Windows CIM으로 확인합니다. 프로세스 명령행을 읽을 수 없거나 소유자를 확인할 수 없으면 준비 완료로 표시하지 않습니다.

VMX와 모든 상위 경로에서 junction·symlink를 거부합니다. DPAPI 비밀은 같은 보호 폴더의 임시 파일을 완전히 쓰고 ACL을 적용한 뒤 최종 이름으로 원자적으로 옮깁니다. 10분 넘게 남은 임시 파일은 다음 실행에서 정리합니다. 중단 뒤 최종 VNC 비밀은 있는데 VMX 설정이 없거나 불완전하면 도우미가 중단합니다. **VM 전원을 끈 상태에서** COSMOHACK 전용 백업과 VMX를 확인해 복원하고, 고아가 된 COSMOHACK 전용 비밀 파일만 정리한 후 재실행해야 합니다. 다른 연구 VM의 파일은 건드리지 않습니다.

이 VNC 암호는 VM 암호화 암호(`VM_ENCRYPTION_PASSWORD`) 및 `HOST_AGENT_TOKEN`과 별개입니다. 다른 연구 VM의 VNC 포트·설정·암호를 재사용하지 않습니다. 게스트를 켠 뒤 로컬 리스너가 `127.0.0.1:5903`에만 있는지 확인하고, 외부 웹 서버에는 Tailscale 같은 사설 경로의 제한된 포워더로만 연결합니다. helper는 VM을 시작하거나 포워더를 설정하지 않습니다.

WSL 백엔드는 Windows DPAPI 파일을 직접 해독할 수 없습니다. VNC 도우미를 실행한 **동일 Windows 사용자**의 PowerShell에서 다음 순서로 [Sync-CosmoLocalSecrets.ps1](./Sync-CosmoLocalSecrets.ps1)을 실행합니다. 실제 비밀은 터미널에 입력하지 않습니다.

```powershell
& .\vm-agent\Sync-CosmoLocalSecrets.ps1 -WhatIf
& .\vm-agent\Sync-CosmoLocalSecrets.ps1
```

동기화 도우미는 COSMOHACK 전용 VNC DPAPI 파일만 읽습니다. `HOST_AGENT_TOKEN`이 없으면 32바이트 난수의 64자리 hex 값을 만들고 같은 보호 폴더의 `host-agent-token.dpapi`에 DPAPI `CurrentUser`로 저장합니다. 두 비밀의 평문은 `wsl.exe` 자식 프로세스의 **표준 입력**으로만 전달하며 stdout, 인자, 셸 기록에 넣지 않습니다. WSL 수신기는 네이티브 `~/cosmohack/one-click/var/local-secrets` 디렉터리(0700)에 `vnc-password`, `host-agent.token` 파일(각 0600)로 저장합니다. 다른 연구 VM 비밀 파일에는 접근하지 않습니다. [run-local-api.py](../infra/scripts/run-local-api.py)가 두 파일을 검사해 실행 프로세스의 `VNC_PASSWORD`, `HOST_AGENT_TOKEN` 환경에 넣고, Nginx 내부 토큰은 별도 파일에서 읽습니다. 호스트 실행 도우미는 Windows DPAPI 토큰을 동일 Windows 사용자로 복호화합니다. 원격 공개 서버로 배포할 때는 이 WSL 전용 전달 경로 대신 서버 비밀 관리 절차를 마련해야 합니다.

토큰 파일도 임시 파일에 기록·ACL 적용 후 원자적으로 발행합니다. 중단 시 최종 토큰 파일이 만들어졌다면 다음 동기화에서 같은 값을 재사용하고, 임시 파일만 남았다면 새 토큰을 생성합니다. 오래된 임시 파일은 다음 실행에서 정리합니다. 실제 비밀을 사용하지 않는 파일 발행 테스트는 `powershell.exe -NoProfile -ExecutionPolicy Bypass -File vm-agent/tests/test_private_dpapi_file.ps1`로 실행합니다.

## API와 초기화 순서

모든 요청에는 `Authorization: Bearer <HOST_AGENT_TOKEN>`이 필요합니다.

| 요청 | 응답 |
| --- | --- |
| `GET /internal/health` | `ok`, `vm_running`, `vnc_ready`, `app_ready`, `vm_ready` |
| `POST /internal/vm/reset` | 본문 `{"operation_id":"reset_0001"}`, 새 작업 202, 같은 ID 재조회 200 |
| `GET /internal/operations/{operation_id}` | `PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED` 중 작업 상태와 `ready` |

백엔드는 기존 참가자의 WebSocket과 websockify 연결을 먼저 종료하고 완료를 확인한 뒤 사용권을 `RESETTING`으로 바꾸고 초기화를 요청합니다. 에이전트는 Windows `netstat`에서 고정 VNC 포트에 연결된 클라이언트가 있으면 초기화를 거부합니다. 연결이 없을 때 실행 중인 고정 VM을 정지하고 `clean` 스냅샷으로 복원합니다. 복원 후 VM이 이미 실행 중이면 그대로 두고, 꺼져 있을 때만 `vmrun start`를 호출합니다. VNC 포트의 `LISTENING` 상태와 체험 앱 준비 응답, VNC 클라이언트 부재를 모두 확인해야 작업이 `SUCCEEDED`가 됩니다. VNC 포트 확인은 짧은 TCP 접속을 반복하지 않고 운영체제 상태만 읽습니다. 시간 초과나 `vmrun` 실패는 `FAILED`로 남으며 새 참가자를 받지 않습니다.

호스트의 TCP 상태 확인만으로 웹 서버에 남은 브라우저 WebSocket까지 증명할 수는 없습니다. 백엔드는 websockify 연결 종료를 별도로 확인하고, 완료 전에는 다음 사용권을 `READY`로 전환하지 않아야 합니다.

작업 ID는 SQLite에 보관합니다. 동일한 ID는 재실행하지 않습니다. 작업 파일 잠금으로 동일한 저장소를 사용하는 에이전트의 중복 실행도 막습니다. 에이전트가 작업 중 재시작되면 해당 작업을 `FAILED`로 기록하므로 운영자가 VM 상태를 확인한 뒤 새 작업 ID로 다시 초기화해야 합니다. 요청에서 VM 경로, 스냅샷 또는 실행 명령을 받지 않습니다.

VMware를 호출하지 않는 가짜 실행기 테스트: `py -m unittest discover -s vm-agent/tests -v`.
