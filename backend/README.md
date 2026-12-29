# Backend

FastAPI와 SQLite로 익명 브라우저 세션, 단일 VM 사용권, 초기화 상태를 관리합니다. VMware 조작은 인증된 호스트 에이전트가 담당합니다. 호스트 에이전트나 VNC 설정이 빠지면 VM 상태는 `ERROR`이며 사용권을 발급하지 않습니다.

## 실행

Python 3.10 이상에서 저장소 루트를 작업 디렉터리로 사용합니다.

```bash
python -m venv .venv
. .venv/bin/activate
pip install -r backend/requirements.txt
PUBLIC_ORIGIN=http://127.0.0.1:8000 uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Windows PowerShell에서는 환경 변수를 `$env:PUBLIC_ORIGIN='http://127.0.0.1:8000'`으로 설정합니다. 공개 배포에는 실제 HTTPS 주소를 사용합니다. `DATABASE_PATH` 기본값은 `./var/oneclick.sqlite3`이며 자동으로 테이블을 생성합니다. 운영 설정은 저장소의 `.env.example`을 참고하되 실제 비밀값을 Git에 넣지 않습니다.

Vite 개발 서버(`http://127.0.0.1:5173`)로 프론트엔드를 열 때는 백엔드의 `PUBLIC_ORIGIN`도 그 주소로 설정합니다. 브라우저의 Origin과 정확히 일치해야 합니다.

필수 운영 설정: `PUBLIC_ORIGIN`, `DATABASE_PATH`, `HOST_AGENT_BASE_URL`, `HOST_AGENT_TOKEN`, `VNC_HOST`, `VNC_PORT`, `VNC_PASSWORD`, `INTERNAL_AUTH_TOKEN`, `WEBSOCKIFY_BIN`. 마지막에서 두 번째 값은 Nginx의 내부 인증 하위 요청에만 사용합니다. Nginx와 백엔드에는 같은 값이 필요하며 브라우저에는 전달하지 않습니다. `WEBSOCKIFY_BIN`은 설치된 실행 파일의 절대 경로를 지정합니다. `WEBSOCKIFY_BIND`는 `127.0.0.1`만 허용하고 기본 포트는 `6080`입니다. 공개 서버는 HTTPS로 서비스하고 FastAPI는 서버 내부 주소에서만 수신합니다.

## 상태와 API

`POST /api/browser-session`은 HttpOnly 브라우저 쿠키와 `csrf_token`을 발급합니다. 이후 상태 변경 요청은 정확한 `Origin`과 `X-CSRF-Token`을 검사합니다. 시작·종료 요청은 `Idempotency-Key`가 필요합니다. 참가자 API는 [API 계약](../docs/api.md)의 경로를 따릅니다.

시작은 SQLite의 `BEGIN IMMEDIATE` 트랜잭션에서 `READY`인 고정 VM 하나를 `PREPARING`으로 배정합니다. 감시 작업이 호스트 에이전트 준비 상태를 확인한 뒤 `ACTIVE`로 바꾸며 서버 시각으로 만료 시각을 정합니다. 종료나 만료 시 `RESETTING`으로 바꾸고, 호스트 에이전트의 작업 ID를 이용해 스냅샷 복원을 요청합니다. 성공과 준비 확인이 모두 끝나야 `READY`로 돌아갑니다. 서버 재시작 시에도 이전 사용권을 폐기하고 초기화를 다시 요구합니다.

`POST /api/session/desktop-access`는 현재 사용권의 WSS 주소와 **체험 전용** VNC 암호를 반환합니다. Nginx는 WebSocket 연결 전에 `/internal/desktop-auth`로 인증해야 합니다. 이 경로는 내부 비밀 헤더, 쿠키, Origin, 현재 사용권, 만료 시각을 모두 검사합니다. 외부에서 `/internal/*`에 직접 접근할 수 없도록 차단해야 합니다.

백엔드가 websockify를 자식 프로세스로 소유합니다. 초기화 전에 프로세스 그룹을 종료하고 로컬 리스너가 닫혔는지 확인합니다. 호스트 에이전트의 초기화·준비가 성공한 뒤 서버에서 VNC까지의 경로와 RFB 배너를 확인하고 새 websockify를 엽니다. 그 후에만 `READY`를 표시합니다. 반복 상태 확인에서도 VNC 연결의 RFB 배너를 확인해 프록시만 살아 있는 상태를 준비 완료로 표시하지 않습니다. 알 수 없는 프로세스가 6080을 점유하면 안전하게 `ERROR`로 멈춥니다. 운영 서버는 Uvicorn 작업자 하나와 systemd `KillMode=control-group`을 사용해야 재시작 시 자식 연결도 정리됩니다.

호스트 상태 확인이 한 번 실패하면 시작 가능 표시를 내리고 새 시작 요청을 거부합니다. 세 번 연속 실패하면 슬롯을 `ERROR`로 바꿉니다. 호스트·네트워크 원인을 고친 뒤 운영자가 `oneclick-api` 서비스를 재시작해야 초기화와 준비 확인을 다시 수행합니다. `RECONNECT_GRACE_SECONDS`는 연결 끊김 감지가 아직 없으므로 현재 사용하지 않으며, 체험 시간은 서버의 절대 만료 시각을 따릅니다.

게임의 설문·점수 규칙은 아직 팀에서 확정하지 않았습니다. 현재 종료 결과는 `score: null`과 `status: pending`으로 저장합니다. 이 상태를 점수로 표시하지 마세요. 실제 VMware/VNC와 Nginx를 연결한 뒤에는 기존 WebSocket이 끊긴 것을 두 브라우저로 검증해야 합니다.

## 테스트

```bash
pip install -r backend/requirements-dev.txt
python -m pytest backend/tests -q
```

테스트는 임시 SQLite DB와 가짜 호스트 에이전트를 사용하며, 실제 VMware를 조작하지 않습니다.
