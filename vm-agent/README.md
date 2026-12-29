# VMware 호스트 에이전트

주 담당: @harold820. 백엔드 계약은 @taehyeon-git과 맞추고 VM 준비는 @iamgyun과 협업합니다. 에이전트는 체험 VM 내부가 아니라 **VMware를 실행하는 Windows 호스트 PC**에서 실행합니다. `agent.py`는 이슈 #6의 고정 VM 초기화·상태 조회를 구현합니다. #7의 [백엔드 수명 관리](../backend/README.md)가 화면 연결 종료를 확인한 뒤 이 API를 호출하고, 같은 작업 ID의 성공을 확인한 뒤 다음 참가자를 허용합니다.

체험 VM과 `clean` 스냅샷의 준비·검증 절차는 [이슈 #3 기준 상태 문서](../docs/vm-clean-baseline.md)를 따릅니다. [읽기 전용 점검 도우미](Test-CleanVmBaseline.ps1)는 VM 설정과 스냅샷 메타데이터를 확인하며, 실제 복원 검증은 Workstation에서 수행합니다.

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

VM의 전원 상태, 고정 VM 소유 VNC 리스너, 체험 앱 준비 상태를 구분합니다. 실제 VMware 호스트에서의 복원·준비 확인은 배포 전에 검증해야 합니다. VM 암호화 등 추가 인증이 필요한 환경은 해당 제품의 지원된 인증 방식으로 처리합니다.

API 규격은 [내부 관리 API](../docs/api.md)를 따릅니다. VM 파일과 스냅샷은 호스트에 보관하고 GitHub에 올리지 않습니다.

## 실행 설정

Python 3.10 이상을 사용합니다. `agent.py`는 외부 Python 패키지를 요구하지 않으며 `.env` 파일을 자동으로 읽지 않습니다. [루트 환경 변수 예시](../.env.example)는 설계 참고용이며, 실제 값은 호스트 실행 계정의 프로세스 환경 변수에 지정합니다.

| 변수 | 설정 | 용도 |
| --- | --- | --- |
| `HOST_AGENT_TOKEN` | 필수 | 백엔드와만 공유하는 서버 인증 토큰. 충분히 무작위인 32자 이상의 공백 없는 표시 가능 ASCII |
| `VMRUN_PATH` | 필수 | 호스트에 설치된 `vmrun.exe`의 절대 경로 |
| `VMX_PATH` | 필수 | 이 에이전트가 관리할 단일 `.vmx`의 절대 경로 |
| `VM_READY_URL` | 필수 | 게스트 체험 앱의 고정 사설/루프백 IPv4 HTTP 준비 URL. HTTP 200과 `{"ready":true}` 반환 필요. 백엔드 `/api/ready`와 별개 |
| `VM_SNAPSHOT_NAME` | 선택, 기본값 `clean` | 팀 기준 `clean` 스냅샷. 다른 이름은 거부 |
| `HOST_AGENT_BIND` | 선택, 기본값 `127.0.0.1` | 수신 IPv4. RFC1918 또는 Tailscale의 `100.64.0.0/10` 주소와 방화벽 규칙 사용 가능 |
| `HOST_AGENT_PORT` | 선택, 기본값 `9000` | 수신 포트 |
| `VNC_PORT` | 선택, 기본값 `5903` | 고정 VM의 Windows 호스트 루프백 VNC 포트 |
| `HOST_AGENT_DB_PATH` | 선택, 기본값 저장소 `var/host-agent.sqlite3` | 작업 ID 기록용 로컬 SQLite 파일. 일반 상대 경로는 저장소 루트 기준으로 해석하고 완전한 절대 경로도 허용합니다. Windows 드라이브 상대 경로(`D:state\agent.sqlite3`)와 루트 상대 경로(`\state\agent.sqlite3`)는 거부합니다. |
| `VMRUN_TIMEOUT_SECONDS` | 선택, 기본값 `60` | 개별 `vmrun` 호출 제한, 단위 초 |
| `VM_READY_TIMEOUT_SECONDS` | 선택, 기본값 `120` | VNC·앱 준비 확인 제한, 단위 초 |
| `VM_READY_POLL_SECONDS` | 선택, 기본값 `2` | 준비 상태 재확인 간격, 단위 초 |
| `VM_ENCRYPTION_PASSWORD` | 선택, 기본값 없음 | 암호화 VM에서 `vmrun -vp`가 필요한 경우에만 설정하는 호스트 비밀값. 예시 파일에는 값을 넣지 않고 실제 실행 계정의 환경 변수로만 설정 |

Windows 호스트에서 `py vm-agent/agent.py`로 실행합니다. 시작 시 고정 VMX의 `clean` 스냅샷이 정확히 하나 있는지 `vmrun listSnapshots`로 읽기 전용 확인하며 실패하면 포트를 열지 않습니다.

로컬 시연용 `guest-demo.ps1`에서는 게스트 VMnet1 주소의 `http://<게스트-IP>:8765/health`가 화면을 연 뒤 HTTP 200과 `{"ready":true}`를 반환합니다. 이 스크립트는 현재 팀 저장소에 포함되지 않았으므로 팀 VM에서는 체험 앱의 준비 서비스를 별도로 준비해야 합니다. 배포 전에 `clean` 복원 후 해당 서비스가 실제로 실행되고, 호스트에서 고정 `VM_READY_URL`로 200/`{"ready":true}`를 읽는지 확인하세요. 백엔드 `/api/ready`는 DB 준비 상태를 확인하며 게스트 앱의 준비 응답을 대신하지 않습니다.

이전 버전에서 `HOST_AGENT_DB_PATH`를 상대 경로로 지정했다면 업데이트 전에 에이전트를 종료하고 **기존 실행 디렉터리 기준**의 SQLite 파일을 확인하세요. 그 파일의 절대 경로를 `HOST_AGENT_DB_PATH`에 설정하면 같은 작업 기록을 계속 사용합니다. 새 저장소 루트 기준 위치로 옮기는 경우에도 에이전트를 완전히 종료한 뒤 기존 DB를 그 위치로 옮겨야 합니다. 빈 DB로 시작하면 같은 작업 ID의 복원을 다시 실행할 수 있습니다. 기존 절대 경로나 기본 경로를 사용했다면 이동할 필요가 없습니다.

에이전트는 공개 주소에 바인딩하지 않습니다. 원격 백엔드가 필요하면 Tailscale 같은 사설 연결의 호스트 주소에만 바인딩하고, 호스트 방화벽에서 **그 백엔드만** 관리 포트에 접근하도록 제한합니다. 토큰과 암호는 브라우저·로그·저장소에 넣지 않습니다. VMware `vmrun -vp` 실행 중에는 VM 암호화 암호가 호스트 프로세스 목록의 명령행 인수로 보일 수 있으므로 호스트 계정 접근도 제한해야 합니다.

## 내부 API와 초기화 순서

모든 요청에는 `Authorization: Bearer <HOST_AGENT_TOKEN>`이 필요합니다. 요청에서 VM 경로·스냅샷·명령·준비 확인 URL을 받지 않습니다.

| 요청 | 응답 |
| --- | --- |
| `GET /internal/health` | `ok`, `vm_running`, `vnc_ready`, `app_ready`, `vm_ready` |
| `POST /internal/vm/reset` | 본문 `{"operation_id":"reset_0001"}`. 새 작업 202, 같은 ID 재조회 200 |
| `GET /internal/operations/{operation_id}` | `PENDING`·`RUNNING`·`SUCCEEDED`·`FAILED`, `ready`와 실패 코드 |

`/internal/health`의 `vm_ready`는 조회 시점의 VM 전원·VNC 리스너·게스트 앱 준비 상태만 나타냅니다. 특정 `clean` 복원 작업의 완료 증거는 아닙니다. #7 백엔드는 다음 참가자를 배정하기 전에 자신이 요청한 `operation_id`를 조회해 `SUCCEEDED`와 `ready: true`를 확인해야 합니다.

작업 ID는 로컬 SQLite 저널에 남겨 같은 ID가 VM을 다시 복원하지 않도록 합니다. 다른 ID의 초기화가 진행 중이면 거부합니다. 최종 상태 저장이 일시적으로 실패하면 VM 복원은 다시 실행하지 않고 저장만 최대 3회 시도합니다. DB를 계속 사용할 수 없으면 초기화·작업 조회에 503 `JOURNAL_UNAVAILABLE`을 반환합니다. DB가 복구되고 실행 중인 워커가 없을 때 다음 초기화·작업 조회에서 남은 `PENDING`·`RUNNING` 작업을 `FAILED`/`JOURNAL_WRITE_FAILED`로 정리합니다. 에이전트가 작업 중 재시작되면 해당 작업을 `FAILED`/`AGENT_RESTARTED`로 기록하므로 운영자가 VM 상태를 확인한 뒤 새 ID로 다시 요청해야 합니다.

백엔드는 기존 참가자의 WebSocket과 websockify 연결을 먼저 종료하고 완료를 확인한 뒤 초기화를 요청해야 합니다. 에이전트는 고정 VNC 포트에 클라이언트가 남아 있으면 `VNC_CLIENTS_ACTIVE`, TCP 상태 조회에 실패하면 `VNC_PROBE_UNAVAILABLE`, 리스너의 고정 VM 소유를 확인하지 못하면 `VNC_OWNER_UNVERIFIED`로 작업을 실패 처리하고 VM 변경을 중단합니다. 연결이 정리되면 실행 중인 VM을 정지하고 `clean`으로 복원합니다. 복원 후 VM이 꺼져 있을 때만 시작하며 VM 전원·고정 VM 소유 VNC 리스너·게스트 앱 HTTP 준비 응답이 확인된 경우에만 `SUCCEEDED`/`ready: true`가 됩니다. 호스트의 TCP 상태만으로 웹 서버의 WebSocket 종료까지 증명할 수는 없으므로 #7의 연결 정리가 별도로 필요합니다.

## 검증

아래 테스트는 가짜 VM 실행기와 임시 DB를 사용하며 실제 VM을 정지하거나 복원하지 않습니다.

```powershell
py -3 -m unittest discover -s vm-agent/tests -p 'test_*.py' -v
```

Windows와 Ubuntu CI에서 실행하며 Windows 전용 PowerShell 검증은 Ubuntu에서 건너뜁니다. 실제 호스트의 `clean` 복원·VNC 소유 확인·앱 준비 URL은 배포 전에 따로 점검해야 합니다.
