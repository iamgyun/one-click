# Backend

주 담당: @taehyeon-git. 보조: @harold820 (VM 에이전트·연동), @iamgyun (상태 전이·결과 API).

Python 3.14 + FastAPI + SQLite + SQLAlchemy + Alembic을 사용합니다. 의존성은 **uv 0.14.0과 `uv.lock`**으로 관리합니다. 참가자 인증·단일 사용권에 더해 #7의 준비 확인·ACTIVE 전환·종료·만료·재접속 유예·초기화와 #13의 회차별 최종 답안 저장·서버 채점을 구현합니다. FastAPI가 `/ws/desktop`의 실제 WebSocket/TCP 연결을 관리하며, 기존 화면 연결을 종료한 뒤에만 호스트 복원을 요청합니다.

#27의 Pages·VNC 릴레이와 #28의 호스트 에이전트 계약을 사용합니다. 실제 VMware 환경의 복원·게스트 준비 URL·참가자 데이터 제거는 별도 현장 검증 대상입니다.

운영 배포는 [#15 절차](../docs/deployment-runbook.md)를 따릅니다. `APP_ENV=production`은 `ORIGIN_SHARED_SECRET`도 필수입니다. 백엔드를 정지한 상태에서 `uv run --locked --no-dev python -m app.deploy_check`로 운영 설정과 기존 DB의 migration head·필수 구조를 확인할 수 있습니다. 이 명령은 API·VM을 시작하지 않고 DB를 변경하지 않으며, 실제 HTTPS/WSS·복원 검증은 별도로 수행합니다.

## 로컬 실행

Python 3.14와 uv 0.14.0을 준비합니다. uv가 없으면 `python -m pip install uv==0.14.0`으로 설치할 수 있습니다. [공식 설치 안내](https://docs.astral.sh/uv/getting-started/installation/)도 참고하세요.

저장소 루트에서 아래 명령을 실행합니다. 가상 환경은 uv가 `backend/.venv`에 생성하며 별도 활성화가 필요하지 않습니다.

```powershell
cd backend
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --locked --dev
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

위는 PowerShell 명령입니다. macOS/Linux에서는 `backend/`에서 `.env`가 없을 때 `cp .env.example .env`로 복사하고 같은 uv 명령을 사용합니다. 기존 `.env`가 있으면 덮어쓰지 말고 새 항목을 반영합니다. 루트의 `.env.example`은 설계 참고용이므로 복사하지 않습니다.

코드의 `COOKIE_SECURE` 기본값은 `true`입니다. 예제 `.env`는 HTTP 루프백에서 쿠키를 보낼 수 있도록 **개발 전용 `COOKIE_SECURE=false`**를 명시합니다. 운영에서는 HTTPS Origin과 `COOKIE_SECURE=true`를 사용해야 합니다. `.env` 없이 HTTP로 실행하면 상태 API는 사용할 수 있지만 Secure 쿠키를 사용하는 세션 흐름은 정상 복구되지 않을 수 있습니다.

- API 프로세스 확인: <http://127.0.0.1:8000/api/health>
- DB 준비 확인: <http://127.0.0.1:8000/api/ready>
- Swagger UI: <http://127.0.0.1:8000/docs>

예제는 `LIFECYCLE_ENABLED=false`로 실제 VM 호출·화면 중계를 비활성화합니다. VM 없이 참가자 API를 확인하는 개발 모드입니다. 실제 운영에서는 아래 설정을 명시적으로 활성화하고 단일 worker로 실행합니다.

## VM 없이 참가자 세션 확인

위 서버를 실행한 상태에서 다른 PowerShell 창에서 확인합니다. 쿠키는 `WebRequestSession`에 보관하고 원문을 출력하지 않습니다.

```powershell
$base = 'http://127.0.0.1:8000'
$bootstrap = Invoke-RestMethod -Method Post -Uri "$base/api/browser-session" `
    -Headers @{ Origin = $base } -SessionVariable participant
$current = Invoke-RestMethod -Uri "$base/api/session/current" -WebSession $participant
$current | ConvertTo-Json -Depth 5
$availability = Invoke-RestMethod -Uri "$base/api/availability"
$availability | ConvertTo-Json
$restored = Invoke-RestMethod -Method Post -Uri "$base/api/browser-session" `
    -Headers @{ Origin = $base } -WebSession $participant
$restored.csrf_token -eq $bootstrap.csrf_token
```

새 DB에서는 현재 체험이 `null`, VM은 `RESETTING`, 사용 가능 여부는 `false`입니다. 마지막 값은 같은 참가자의 CSRF 토큰을 복구했으므로 `True`입니다. 다른 `WebRequestSession`으로 bootstrap하면 새 참가자가 됩니다. 시작 요청은 `Origin`, `X-CSRF-Token`, `Idempotency-Key`와 `{"scenario":"incident-response"}`가 필요하지만 초기 VM은 409 `VM_NOT_READY`로 거부합니다.

테스트는 가짜 에이전트·합성 TCP·임시 DB로 상태 전이를 검증합니다. 공개 상태 변경 API나 VM이 준비됐다고 가정하는 자동 전환은 없습니다. 실제 수명 관리 활성화는 호스트를 변경할 수 있으므로 체험 VM·에이전트와 고정 연결 대상을 먼저 확인합니다.

## 실제 VM 연결과 수명 관리

1. [호스트 에이전트](../vm-agent/README.md), `clean` 스냅샷, 게스트 앱의 준비 서비스를 확인합니다. 에이전트의 준비 URL은 복원 후 실제로 응답해야 합니다.
2. `backend/.env`에 고정 `HOST_AGENT_BASE_URL`, 에이전트와 같은 `HOST_AGENT_TOKEN`, `VNC_HOST`·`VNC_PORT`를 지정하고 `LIFECYCLE_ENABLED=true`로 설정합니다.
3. 마이그레이션 후 한 프로세스·한 worker로 실행합니다. 활성화 상태에서는 자동 reload를 사용하지 않습니다.

```powershell
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

시작 시 기존 사용권을 무효화하고 자체 `clean` 복원 작업을 요청합니다. 같은 로컬 SQLite를 사용하는 다른 수명 관리 프로세스는 잠금으로 시작을 거부합니다. 여러 worker·여러 서버가 같은 VM을 관리하는 구성은 지원하지 않습니다.

- 자체 초기화 작업의 `SUCCEEDED`와 `ready:true`를 확인해야 `READY`로 전환합니다. health의 준비 응답만으로 복원 완료를 가정하지 않습니다.
- 배정 후 `PREPARING`에서 에이전트 준비를 확인하고 `ACTIVE`로 전환할 때 서버가 1,200초(20분)의 만료 시각을 한 번 설정합니다. 새로고침·재접속은 이를 연장하지 않습니다.
- 처음 화면에 연결하지 않거나 연결이 끊기면 기본 60초 유예를 적용합니다. 같은 사용권으로 복귀하면 이어가며, 유예가 지나면 종료·복원합니다.
- 연결된 화면은 보이는 동안 15초마다 인증된 heartbeat를 보냅니다. 프록시가 끊어진 WebSocket을 반쯤 열린 상태로 남겨도 마지막 heartbeat 후 `HEARTBEAT_TIMEOUT_SECONDS`에 회수합니다. 실제 WebSocket 종료가 기록되면 그 시각부터 `RECONNECT_GRACE_SECONDS` 유예를 유지하며, heartbeat가 체험의 20분 만료 시각을 연장하지 않습니다.
- 연결 해제 기록이 DB 잠금으로 실패하면 최초 끊김 시각을 보존해 worker가 재시도합니다. 재접속은 이 기록을 먼저 반영하며, DB 복구 시점부터 유예를 다시 계산하지 않습니다.
- 한 사용권의 새 제어 연결은 기존 연결을 종료하고 대체합니다. 직접 종료·만료 시 `RESETTING` 전환 → WebSocket/VNC 작업 종료 확인 → 에이전트 복원 → 준비 확인 순서로 처리합니다.
- 초기화 ID와 기한을 DB에 저장합니다. 응답 유실 시 같은 ID를 재요청·조회하며, 서버 재시작도 진행 중 ID를 보존합니다. 실패·기한 초과는 `ERROR`로 남고 새 참가자를 받지 않습니다.

에이전트의 알려진 초기화 실패 코드(`VMRUN_TIMEOUT`, `VNC_CLIENTS_ACTIVE`, `READY_TIMEOUT` 등)는 내부 작업의 `error_code`에 보존합니다. 알 수 없는 코드는 `RESET_FAILED`로 기록하며, 참가자 결과 API에는 내부 코드 대신 일반화된 복원 상태만 반환합니다.

운영자가 원인을 해결한 뒤 서버와 같은 DB·환경을 사용하는 로컬 터미널에서 실행합니다.

```powershell
uv run --locked python -m app.lifecycle_cli retry-reset
```

이 명령은 `ERROR`에서만 새 초기화 작업을 예약합니다. 실행 중인 worker가 처리하고, 성공 확인 전까지 READY로 바꾸지 않습니다. 임의 VM·경로·명령을 지정하는 옵션은 없습니다.

화면 연결 종료가 확인되지 않으면 복원을 요청하지 않습니다. 서버 종료 중에도 정리를 확인할 수 없으면 런타임 잠금을 유지하고 오류로 종료합니다. 이 경우 이전 백엔드 프로세스가 완전히 끝났는지 확인한 뒤 재시작하고 복구를 진행합니다.

기본 화면 경로는 `Pages → Funnel → FastAPI /ws/desktop → Windows relay 5905 → VMware VNC 5903`입니다. WSL은 mirrored networking 전제를 확인합니다. [인프라 안내](../infra/README.md)를 따르고 `/ws/desktop`을 독립 websockify로 우회하지 않습니다. 우회 연결은 백엔드가 종료 완료를 보장할 수 없습니다.

## VM 최종 답안 저장과 서버 채점

[#9의 고정 계약](../scenarios/contracts/incident-response.v1.json)을 따릅니다. 웹 소유자가 쿠키·Origin·CSRF로 `POST /api/session/answer-pairings`를 호출하고, VM C# 호스트는 일회용 코드를 `/api/session/answer-pairings/claim`에서 회차 전용 토큰으로 교환합니다. EXE는 10문항과 28번 결정을 완성한 뒤 Bearer·Idempotency-Key로 `POST /api/session/answers`에 최종 snapshot을 제출합니다. 웹은 쿠키 인증의 `GET /api/session/answers?session_id=<UUID>`로 본인 저장 결과를 조회합니다.

새 체험에는 `incident-response.v1`을 고정하며 서버가 정수 선택 ID로 점수·결말을 계산합니다. 22번은 실제 선택 항목의 집합을 사용합니다. 클라이언트 점수·결말·개인 입력 원문은 받지 않습니다. 답안과 결과는 회차당 하나만 확정하고, 응답 유실에는 같은 토큰·키·본문으로 최초 커밋 후 120초 동안 같은 receipt만 재응답합니다. 제출은 사용권을 연장하거나 VM을 자동 종료하지 않습니다.

답안·receipt는 `max(원래 참가자 인증 만료, 제출 후 120초)`까지 보관합니다. 앱 시작 시와 실행 중 60초 간격의 정리 작업이 만료 결과와 불필요한 코드·토큰 digest를 제거합니다. 코드·토큰 원문은 저장하지 않습니다. #12 웹 화면과 #14 C# 전송 어댑터·제출 후 동결은 별도 연동 범위입니다. [최종 답안 제출 안내](../docs/answer-submission.md)에 전체 API·예시·오류·보관 정책을 정리했습니다.

## 설정

우선순위는 실행 환경변수 → `backend/.env` → 기본값입니다. `.env`와 상대 DB 경로는 실행 위치와 관계없이 `backend/`를 기준으로 해석합니다.

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `APP_ENV` | `development` | `development`, `test`, `production`. production은 HTTPS Origin과 Secure 쿠키 설정을 검사하지만 TLS 서버를 직접 구성하지 않음 |
| `DATABASE_PATH` | `./var/oneclick.sqlite3` | SQLite 파일 경로. 절대 경로도 허용, `:memory:`는 사용하지 않음 |
| `API_DOCS_ENABLED` | `true` | `false`이면 `/docs`, `/openapi.json` 비활성화 |
| `PUBLIC_ORIGIN` | `http://127.0.0.1:8000` | 브라우저의 표준 HTTP(S) Origin. 소문자 호스트, 기본 포트 생략, 경로·마지막 `/` 없이 지정 |
| `COOKIE_SECURE` | `true` | `false`는 development/test의 루프백 Origin에서만 허용. 예제 `.env`의 false는 로컬 전용 |
| `BROWSER_SESSION_TTL_SECONDS` | `86400` | 참가자 수명, 60~604800초. 재요청으로 연장하지 않음 |
| `SESSION_DURATION_SECONDS` | `1200` | ACTIVE 전환부터의 전체 체험 시간, 60~7200초 |
| `PREPARATION_TIMEOUT_SECONDS` | `60` | 새 사용권의 준비 기한, 1~600초 |
| `LIFECYCLE_ENABLED` | `false` | 실제 에이전트 호출·화면 중계의 명시적 활성화 |
| `LIFECYCLE_POLL_SECONDS` | `1` | 서버 상태 확인 주기 |
| `RECONNECT_GRACE_SECONDS` | `60` | 화면 미연결·연결 끊김 유예 |
| `HEARTBEAT_TIMEOUT_SECONDS` | `60` | 열린 화면의 마지막 heartbeat 이후 회수 기한. 15초 전송 간격의 지연을 감안해 최소 45초 |
| `RESET_TIMEOUT_SECONDS` | `600` | 연결 정리·초기화 전체 기한 |
| `HOST_AGENT_BASE_URL` | `http://127.0.0.1:9000` | 고정 사설/루프백·Tailnet IPv4 HTTP(S) origin |
| `HOST_AGENT_TOKEN` | 빈 값 | 활성화 시 필수. 에이전트와 같은 최소 32자 표시 가능 ASCII 토큰 |
| `HOST_AGENT_TIMEOUT_SECONDS` | `5` | HTTP 호출당 제한 시간 |
| `VNC_HOST` / `VNC_PORT` | `127.0.0.1` / `5905` | 고정 사설 IPv4 TCP 대상, 브라우저 요청으로 지정 불가 |
| `ORIGIN_SHARED_SECRET` | 빈 값 | Pages와 같은 secret. 설정 시 HTTP/WS의 `X-Edge-Secret` 검사 |
| `INTERNAL_AUTH_TOKEN` | 빈 값 | 신뢰 프록시 전용 비밀값, 공백·제어 문자 없는 최소 32자 표시 가능한 ASCII. 빈 값이면 내부 화면 인증을 항상 거부 |
| `VNC_PASSWORD` | 빈 값 | 선택적인 체험용 VNC 암호. 현재 ACTIVE 소유자의 화면 접속 응답에만 포함 |

잘못된 설정은 시작 시 오류로 처리합니다. `.env`의 알 수 없는 항목도 오류이므로 새 설정을 추가할 때는 `app/config.py`와 `.env.example`을 함께 수정합니다. 운영용 설정과 배포는 #15에서 추가합니다.

## DB와 마이그레이션

`alembic upgrade head`로 `0005_answers`까지 적용합니다. 순서는 `0003_lifecycle → 0004_desktop_heartbeat → 0005_answers`이며 Alembic head는 하나입니다. 이미 heartbeat revision을 적용한 DB도 같은 명령으로 업그레이드합니다. 참가자·체험·사용권에 더해 종료 이유·시각·재접속 기한·마지막 화면 heartbeat, 초기화 작업과 참가자별 최신 종료 결과 포인터, 종료 요청 키를 저장합니다. #13은 회차 계약 버전, 연결 코드·토큰 digest, claim 시도 예산, 유일한 최종 답안·서버 채점 결과와 receipt를 추가합니다. 참가자 입력 원문은 저장하지 않습니다. API 시작 시 자동 마이그레이션이나 `create_all()`은 실행하지 않으며 수명 관리 활성화 시 준비되지 않은 DB는 시작을 거부합니다.

마이그레이션 전 체험의 `contract_version`은 null로 남습니다. 기존 회차의 코드 발급은 409 `CONTRACT_NOT_PINNED`로 거부하며 종료·복원 후 새 체험에서 연결합니다. 콘텐츠 버전을 과거 회차에 소급 지정하지 않습니다.

- `vm_slots`는 `id = 1` 제약과 기본키로 **최대 한 행**만 허용합니다.
- 최초 행은 `vm_id = demo-01`, `state = RESETTING`입니다. 실제 VM 준비를 확인하기 전에는 배정 가능한 `READY`로 간주하지 않습니다.
- 이미 적용한 마이그레이션을 다시 실행해도 현재 상태를 덮어쓰지 않습니다.
- 배정 트랜잭션의 첫 쓰기에서 SQLite 쓰기 잠금을 얻고, 현재 포인터가 없는 `READY` VM만 `PREPARING` 체험에 배정합니다. 다른 프로세스의 요청도 같은 DB 잠금으로 직렬화됩니다.
- 같은 참가자의 유효한 사용권은 재사용합니다. 과거 키·만료된 사용권은 재사용하지 않으며 자동으로 VM을 반환하지 않습니다.
- `/api/ready`는 DB 연결, 마이그레이션 버전, 기본 행을 확인합니다. **VM 연결·초기화 완료를 뜻하지 않습니다.**
- DB 미생성, 버전 불일치, 기본 행 누락, 읽기 실패 시 `/api/ready`는 503을 반환하고 `/api/health`는 계속 200을 반환합니다.

모델 변경 시 마이그레이션을 만들고 생성된 코드를 리뷰합니다. `downgrade`는 데이터를 삭제할 수 있으므로 개발용 임시 DB에서만 검증합니다.

```bash
uv run --locked alembic revision --autogenerate -m "describe schema change"
uv run --locked alembic upgrade head
uv run --locked alembic check
```

## 코드 구조

```text
backend/
├── app/
│   ├── main.py          # Uvicorn 진입점 (app.main:app)
│   ├── application.py   # 앱 팩터리, lifespan, 라우터 등록
│   ├── config.py        # 설정 검증과 경로 해석
│   ├── database.py      # SQLite 엔진, DB 준비 검사
│   ├── models.py        # SQLAlchemy 모델
│   ├── schemas.py       # 응답 모델
│   ├── errors.py        # 공통 오류 응답
│   ├── security.py      # 쿠키, CSRF, Origin, 화면 소유권 검증
│   ├── session_service.py # 트랜잭션과 사용권 배정
│   ├── game_contract.py # 고정 문제·엄격한 답안 DTO·서버 채점
│   ├── answers_service.py # 회차 연결·최종 제출·보관 정리
│   └── api/             # 공개 API와 내부 화면 인증 라우터
├── migrations/         # Alembic 버전 관리
├── tests/              # 설정, API, DB 제약과 마이그레이션 검증
├── alembic.ini
├── .env.example
├── .python-version
├── pyproject.toml
└── uv.lock
```

후속 기능은 `app/api/`에 라우터를 추가하고 `application.py`에서 등록합니다. 오류는 `ApiError`와 공통 응답 형식을 사용하며, API 변경을 [API 계약](../docs/api.md)에 반영합니다.

기본 화면 경로는 FastAPI의 `/ws/desktop`에서 직접 쿠키·Origin·소유권·만료를 확인합니다. 기존 `/internal/desktop-auth`는 선택적인 Nginx 내부 인증 계약으로 유지합니다. 백엔드 포트는 신뢰 프록시의 접근만 허용하고 Pages 경로에서는 서버 Secret을 일치시킵니다. 모든 응답은 `no-store`이며 토큰·쿠키·VNC 암호 및 예외 상세를 로그에 남기지 않습니다.

## 검증

`backend/`에서 실행합니다. pytest는 임시 디렉터리의 DB만 사용합니다.

```bash
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked pytest -q
uv run --locked alembic upgrade head
uv run --locked alembic check
```

GitHub Actions도 Windows와 Ubuntu에서 잠금 파일 설치, 위 검사와 마이그레이션을 실행합니다. 패키지 변경 시 `uv add` 또는 `uv lock`으로 `pyproject.toml`과 `uv.lock`을 함께 갱신합니다.

## 다음 구현 범위

| 이슈 | 추가할 기능 |
| --- | --- |
| #12 | 웹의 회차 연결 코드·본인 제출 결과·서버 점수 UI |
| #14 | C# 코드 claim·최종 답안 전송·응답 유실 재시도·제출 후 동결 |
| #15·#16·#26 | 실제 배포, 연속 체험·복원·데이터 제거와 VM 격리 검증 |

`GET /api/session/result`는 진행·복원 중에는 409이며 종료 후 `completed`/`interrupted`/`reset_failed`와 종료 이유를 반환합니다. `answer_status`와 `game_result`로 최종 제출 여부·저장된 점수를 구분하고, 동기 채점이므로 `scoring_pending:false`입니다. 미제출을 0점으로 만들거나 복원 실패로 점수를 삭제하지 않습니다. 실제 VMware 복원·열린 화면과 참가자 데이터 제거는 [시연 체크리스트](../docs/demo-checklist.md)에 검증 커밋·환경·결과를 기록합니다.
