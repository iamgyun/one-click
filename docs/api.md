# API 계약과 구현 상태

현재 구현은 익명 인증·단일 사용권에 #7의 서버 수명 관리와 실제 WebSocket/TCP 화면 중계, #13의 회차별 최종 답안 저장·서버 채점을 연결합니다. #27의 Pages 경로와 #28의 호스트 에이전트 API를 사용합니다.

`LIFECYCLE_ENABLED=false`가 기본값이므로 별도 설정 없이 실제 VM을 호출하지 않습니다. 활성화한 서버는 시작 시 기존 사용권을 중단하고 자체 초기화 작업을 생성·복구합니다. WebSocket/TCP 정리와 지정 작업의 성공을 확인한 경우에만 `READY`로 전환합니다. 실제 VM의 복원·게스트 준비 서비스·참가자 데이터 제거와 공개 배포는 현장 검증이 필요합니다. 최종 답안은 안내 화면의 명시적 선택만 평가하며, 웹 UI·EXE 전송 연동은 #12·#14의 후속 범위입니다.

## 구현된 경로

| 메서드 | 경로 | 인증/요청 | 응답 |
| --- | --- | --- | --- |
| GET | `/api/health` | 없음 | 200 `{"status":"ok"}` |
| GET | `/api/ready` | 없음 | DB 준비 시 200 `{"status":"ok","database":"ready"}`, 그 외 503 |
| POST | `/api/browser-session` | 허용된 Origin | 200: 참가자 쿠키 생성/복구, CSRF 토큰과 만료 시각 |
| GET | `/api/availability` | 없음 | 200: VM 상태와 `available`, 참가자 정보 제외 |
| POST | `/api/session/start` | 쿠키 + Origin + CSRF + Idempotency-Key | 202: 새 사용권, 200: 기존 사용권, 409: 배정 불가 |
| GET | `/api/session/current` | 쿠키 | 200: 본인 현재 사용권 또는 `session: null` |
| POST | `/api/session/desktop-access` | 쿠키 + Origin + CSRF + 본문 `lease_id` | 200: 화면 주소, 409: 본인 준비 중, 403: 접근 불가 |
| POST | `/api/session/heartbeat` | 쿠키 + Origin + CSRF + 본문 `lease_id` | 200 `{"ok":true}`: 연결된 화면의 활동 갱신, 403/409: 사용권·연결 거부 |
| POST | `/api/session/end` | 쿠키 + Origin + CSRF + Idempotency-Key + 본문 `lease_id` | 202: 종료·복원 예약, 200: 이미 끝난 본인 체험 |
| POST | `/api/session/answer-pairings` | 소유 웹: 쿠키 + Origin + CSRF | 201: 현재 ACTIVE 회차의 연결 코드 발급/재발급 |
| POST | `/api/session/answer-pairings/claim` | EXE C#: 일회용 연결 코드 | 200: 회차 전용 제출 토큰 |
| POST | `/api/session/answers` | EXE C#: Bearer + Idempotency-Key | 201: 최초 저장·서버 채점, 200: 같은 요청 receipt |
| GET | `/api/session/answers?session_id=<UUID>` | 소유 웹: 쿠키 | 200: 본인 최종 제출 결과 또는 미제출 null |
| GET | `/api/session/result` | 쿠키 | 200: 본인 최신 종료·복원 상태와 저장된 게임 결과/null, 409: 진행·복원 중 |
| GET | `/internal/desktop-auth` | 신뢰 프록시 전용 헤더와 원본 쿠키·Origin | 204: 연결 허용, 401/403: 거부 |
| WebSocket | `/ws/desktop?lease_id=<UUID>` | 쿠키 + Origin + 현재 ACTIVE 사용권 | 바이너리 RFB 중계. 인증 실패·비활성·만료 시 거부 |

`/docs`와 `/openapi.json`에는 공개 API만 표시합니다. 내부 화면 인증은 OpenAPI에서 제외합니다. `/api/ready`는 DB 연결, 마이그레이션 버전과 VM 기본 행을 검사하며, VM이 체험 가능한지는 `/api/availability`로 확인합니다.

Swagger에서는 먼저 `/api/browser-session`을 실행한 뒤 반환된 CSRF 토큰을 `X-CSRF-Token` 입력에 넣습니다. 시작 요청에는 `Idempotency-Key`도 지정합니다. Origin과 HttpOnly 쿠키는 브라우저가 자동으로 전송하며 수동 입력하지 않습니다. OpenAPI는 쿠키 인증 방식과 필수 헤더, 오류 응답을 포함합니다.

## 서버 수명 관리

활성화에는 마이그레이션과 단일 로컬 worker가 필요합니다. 같은 SQLite를 쓰는 다른 수명 관리 프로세스는 시작 잠금으로 거부합니다. 네트워크 호출 동안 DB 쓰기 트랜잭션을 유지하지 않습니다.

1. 서버 시작 시 기존 PREPARING/ACTIVE 체험은 중단 기록으로 남기고 `RESETTING`으로 전환합니다. 진행 중 초기화 ID가 있으면 보존합니다.
2. 기존 화면·TCP 작업을 종료하고 새 연결을 막은 뒤 고정 `operation_id`로 초기화를 요청합니다. 응답 유실은 같은 ID로 재시도합니다.
3. 지정 작업의 `status: SUCCEEDED`와 `ready:true`를 확인해야 `READY`가 됩니다. 실패·기한 초과는 `ERROR`이며 재배정하지 않습니다.
4. 배정한 PREPARING 체험은 에이전트 준비 확인 후 ACTIVE가 됩니다. 그 시각부터 기본 1,200초(20분)의 `expires_at`을 한 번 설정합니다.
5. 처음 화면에 접속하지 않거나 연결이 끊기면 기본 60초 유예를 적용합니다. 같은 사용권 재접속은 이어가되 전체 제한 시간을 연장하지 않습니다.
   유예 기한을 지난 접속은 worker의 다음 만료 처리 전이라도 인증·연결 등록 단계에서 거부합니다.
   DB 잠금으로 연결 해제 기록이 실패하면 최초 끊김 시각을 보존해 재시도합니다. 재접속도 이 기록을 먼저 반영하므로 DB 장애·연결 등록 취소가 유예를 연장하지 않습니다.
6. 직접 종료·전체 만료·참가자 쿠키 만료·재접속 유예 만료·준비 시간 초과는 ENDED/EXPIRED로 기록하고 다시 화면 정리·복원을 수행합니다.

초기화 제한은 `RESET_TIMEOUT_SECONDS`(기본 600초), 확인 주기는 `LIFECYCLE_POLL_SECONDS`(기본 1초)입니다. `ERROR`는 재시작만으로 해제하지 않습니다. 운영자가 원인을 해결한 뒤 로컬 `python -m app.lifecycle_cli retry-reset`으로 새 초기화를 예약합니다. 성공 전까지 READY가 되지 않습니다.

## 공통 규칙

- 공개 배포는 웹 페이지, `/api/*`, `/ws/*`가 같은 HTTPS Origin을 사용합니다. 별도 Origin의 개발 프론트엔드는 API 프록시를 구성합니다. CORS 허용 목록은 이번 구현에 없습니다.
- `PUBLIC_ORIGIN`은 브라우저가 보내는 표준 Origin 형식이어야 합니다. 호스트는 소문자로 쓰고 기본 포트(`https`의 443, `http`의 80), 경로, 마지막 `/`, 쿼리·fragment를 생략합니다. 형식이 다른 설정은 시작 시 거부합니다. 요청의 `Origin`은 설정값과 정확히 일치해야 하며, 누락·중복도 거부합니다.
- 익명 쿠키 이름은 `oneclick_session`이며 `HttpOnly; Secure; SameSite=Lax; Path=/`를 사용합니다. HTTP 루프백 개발에서만 `COOKIE_SECURE=false`를 설정할 수 있습니다.
- 인증 쿠키 원문은 DB에 저장하지 않고 SHA-256 해시로 조회합니다. 참가자 ID와 사용권 ID는 인증 토큰이 아닙니다.
- `POST /api/browser-session`은 CSRF 발급 전 경로이므로 Origin을 검사합니다. 시작과 화면 접속 정보 요청은 `X-CSRF-Token`도 검사합니다.
- 모든 응답에 `Cache-Control: no-store`를 적용합니다. 쿠키, CSRF 토큰, 내부 토큰, VNC 암호를 로그에 기록하지 않습니다. 오류 응답은 제출한 값이나 SQL·예외 상세를 포함하지 않으며, HTTP 미들웨어도 예상치 못한 예외의 상세가 Uvicorn 로그에 전달되지 않도록 처리합니다.
- 시각은 서버 기준 UTC ISO 8601 문자열입니다. 새로고침이나 재요청으로 참가자/사용권 만료 시각을 연장하지 않습니다.

## 브라우저 세션

QR에는 공통 웹 주소만 넣습니다. 웹 진입 시 `/api/browser-session`을 호출합니다.

```json
{
  "csrf_token": "<현재 참가자의 CSRF 토큰>",
  "expires_at": "2027-01-01T09:00:00Z"
}
```

유효한 쿠키가 있으면 같은 참가자와 CSRF 토큰을 반환합니다. 쿠키가 없거나 무효·만료이면 새 참가자 세션과 쿠키를 생성합니다. 기본 참가자 수명은 86,400초이며 기존 세션 복구 시 갱신하지 않습니다. bootstrap 이외의 인증 필요 API는 무효 쿠키에 401 `AUTH_REQUIRED`를 반환합니다.

같은 브라우저의 새로고침은 유효한 쿠키로 참가자 세션을 복구합니다. 다른 휴대폰·브라우저·시크릿 창은 별도 쿠키 저장소이므로 새 참가자 세션을 가집니다. 참가자가 늘어도 VM은 한 대이며, QR 접속만으로 VM 사용권을 배정하지 않습니다.

## 식별자

| 식별자 | 형식 | 의미 |
| --- | --- | --- |
| `browser_session_id` | UUID v4 | DB 내부 참가자 식별자. bootstrap 응답에 노출하지 않음 |
| `session_id` | UUID v4 | 한 번의 통합 미션 체험. 브리핑부터 결과까지 같은 ID |
| `lease_id` | UUID v4 | 해당 체험의 VM 사용권. 과거 연결과 현재 배정을 구분 |
| `vm_id` | `demo-01` | 고정된 단일 VM |
| `scenario` | `incident-response` | 입력 유출 → 파일 잠금 → 대응·복구 통합 미션 |
| `contract_version` | `incident-response.v1` | 새 체험에 고정하는 문제·선택·채점·결말 버전 |
| `stage_id` | `01`~`34` 문자열 | #9의 고정 장면 ID. 단계가 바뀌어도 세션/사용권 유지 |
| `question_id` / `choice_id` | 두 자리 문자열 / 고정 정수 | 최종 답안 계약의 문제 키와 선택 ID. 표시 순서·번역으로 재계산하지 않음 |

## 시작과 현재 사용권

시작 요청에는 다음 본문과 `Idempotency-Key`를 보냅니다. 키는 **1~128자**, 정규식 `[A-Za-z0-9._:-]{1,128}`을 만족하는 단일 헤더여야 합니다. UUID 문자열을 사용할 수 있습니다.

```json
{"scenario": "incident-response"}
```

배정은 SQLite 트랜잭션의 첫 쓰기에서 단일 VM 행의 잠금을 얻은 후 판단합니다. 프로세스 메모리의 플래그를 사용하지 않습니다. `READY`이고 현재 체험 포인터가 비어 있을 때만 새 체험과 사용권을 만들며 VM·체험 상태는 `PREPARING`이 됩니다.

- 다른 참가자가 점유 중이면 409 `VM_BUSY`입니다. `RESETTING`·`ERROR` 등 준비되지 않은 상태에서는 409 `VM_NOT_READY`입니다.
- 같은 참가자의 현재 유효한 사용권이 있으면 새 키를 사용해도 기존 사용권을 200으로 반환합니다.
- 같은 참가자의 같은 키·같은 본문 재요청은 **현재 유효한 같은 사용권**을 200으로 반환합니다. 응답의 서버 시각·현재 상태는 갱신될 수 있습니다.
- 같은 키에 다른 본문은 409 `IDEMPOTENCY_CONFLICT`입니다. 이전 키가 가리키는 사용권이 만료됐거나 현재 배정이 아니면 409 `STALE_REQUEST`이며 새 체험을 만들지 않습니다.
- 새 키로 만료된 본인 사용권을 재사용하려 해도 409 `SESSION_EXPIRED`입니다. 만료만으로 VM을 자동 반환하거나 다음 참가자에게 배정하지 않습니다.
- 키는 참가자별로 구분합니다. 서로 다른 참가자가 같은 문자열을 사용해도 요청을 공유하지 않습니다.

새 사용권 응답 예시:

```json
{
  "session": {
    "session_id": "9b33e0ea-9a27-4e46-b287-02706c31f705",
    "lease_id": "a5b69c21-7ed1-4e5e-bc2f-49092f00efce",
    "status": "PREPARING",
    "scenario": "incident-response",
    "expires_at": null
  },
  "server_time": "2027-01-01T09:00:00Z"
}
```

준비 기한은 배정 시 `PREPARATION_TIMEOUT_SECONDS`(기본 60초)로 기록합니다. `PREPARING`에서는 화면 접근을 허용하지 않습니다. 수명 관리가 실제 에이전트 준비를 확인한 뒤 ACTIVE·만료 시각을 설정합니다.

`GET /api/session/current`는 본인이 소유한 현재 VM 포인터의 체험을 반환하며, 없거나 다른 참가자가 사용 중이면 `session: null`입니다. 인증 쿠키가 없으면 401입니다. 종료된 현재 체험은 복원 완료까지 ENDED/EXPIRED로 조회되고, 성공 후 포인터를 해제하면 null입니다. worker 주기 전에 만료된 ACTIVE가 잠시 보이더라도 화면 인증·시작 재요청은 서버 시각으로 별도 검사해 거부합니다.

새 체험은 생성 시 `incident-response.v1`을 고정합니다. `0005_answers` 이전의 체험에는 버전을 소급 지정하지 않습니다. 기존 버전 없는 회차의 답안 연결은 409 `CONTRACT_NOT_PINNED`이며 종료·복원 후 새 체험에서 시작합니다.

## 화면 접속 정보

`POST /api/session/desktop-access`에 현재 체험의 `lease_id`를 보냅니다.

```json
{"lease_id": "a5b69c21-7ed1-4e5e-bc2f-49092f00efce"}
```

참가자 인증, CSRF, Origin에 더해 현재 포인터, 소유자, VM과 체험의 `ACTIVE` 상태, 만료 전을 모두 검사합니다. 본인 현재 사용권이 유효한 `PREPARING`이면 409 `DESKTOP_NOT_READY`, 다른 사용자·과거 사용권·만료·기타 비활성 상태는 403 `DESKTOP_FORBIDDEN`입니다.

```json
{
  "websocket_url": "wss://play.example.com/ws/desktop?lease_id=a5b69c21-7ed1-4e5e-bc2f-49092f00efce",
  "vnc_credentials": {"password": "<설정된 체험용 VNC 암호>"}
}
```

주소는 `PUBLIC_ORIGIN`에서 만들며 쿠키·암호·내부 토큰을 URL에 넣지 않습니다. `VNC_PASSWORD`가 비어 있으면 `vnc_credentials`를 생략하고, 설정돼 있으면 현재 ACTIVE 소유자에게만 반환합니다. 실제 연결은 다음 WebSocket 경로에서 생성합니다.

## 실제 화면 연결: `/ws/desktop`

FastAPI가 현재 쿠키·Origin·사용권 소유·상태·만료를 검증하고 고정 `VNC_HOST:VNC_PORT`에 TCP로 연결합니다. 바이너리 RFB만 중계하며 대상 주소·명령을 브라우저가 지정할 수 없습니다. 같은 사용권의 새 연결은 이전 제어 연결을 종료하고 대체합니다.

같은 사용권의 새 연결이 기존 연결을 대체하면 기존 탭에 WebSocket 종료 코드 `4001`, 사유 `DESKTOP_REPLACED`를 전달합니다. 해당 탭은 자동 재접속을 멈추고 사용자의 명시적인 재연결을 기다립니다. 일반 VNC 연결 종료·종료 요청·만료 정리는 기존 `1000`이며, `1000` 자체를 탭 교체로 판단하지 않습니다. 연결 교체는 체험을 종료하거나 `expires_at`을 연장하지 않습니다. noVNC 1.7.0의 native WebSocket 연동 방법과 프론트 확인 기준은 [탭 교체 처리 안내](desktop-handoff.md)를 따릅니다.

화면에 연결된 탭은 보이는 동안 15초마다 `/api/session/heartbeat`를 보냅니다. 탭을 닫거나 숨기거나 화면 연결이 끊기면 갱신을 멈춥니다. WebSocket 종료가 서버까지 전달되면 종료 시각부터 기본 60초 재접속 유예를 적용합니다. 프록시가 끊어진 WebSocket을 계속 열어 두어도 마지막 heartbeat에서 60초가 지나면 서버가 사용권을 종료하고 화면·TCP 연결을 정리한 뒤 VM을 복원합니다. Heartbeat는 20분의 `expires_at`을 변경하지 않으며, 소유자·CSRF·현재 ACTIVE 연결을 검증합니다.

서버 종료·만료·초기화 시 현재 WebSocket과 VNC TCP 작업을 정리합니다. 화면을 떠나는 것은 VM 전원을 수동으로 끄는 것과 다릅니다. 기본 Pages/Funnel 경로는 이 FastAPI endpoint로 직접 중계해야 하며, 독립 websockify 우회는 현재 연결 레지스트리의 종료 보장을 받지 못합니다.

Pages의 `ORIGIN_SHARED_SECRET`을 백엔드에도 설정하면 HTTP/WS의 `X-Edge-Secret`을 검사합니다. Pages가 외부 헤더를 서버 Secret으로 덮어쓰도록 유지합니다. 백엔드에는 Secret·VNC·에이전트의 사설 접근 제한을 적용합니다.

## 종료 요청과 수명 관리 결과

`POST /api/session/end`는 현재 체험의 `lease_id`를 받으며 시작과 같은 형식의 `Idempotency-Key`를 요구합니다.

```json
{"lease_id":"a5b69c21-7ed1-4e5e-bc2f-49092f00efce"}
```

소유권과 상태를 확인한 뒤 종료 기록·초기화 작업·요청 키를 한 트랜잭션에 저장합니다. 새 종료는 202, 이미 끝난 본인 사용권의 재요청은 200입니다. 같은 키에 다른 사용권은 409 `IDEMPOTENCY_CONFLICT`입니다. 지연된 과거 체험의 요청은 다음 체험을 종료하거나 새 초기화를 만들지 않습니다.

`GET /api/session/result`는 참가자별 최신 종료 체험과 최신 초기화 작업의 포인터를 사용합니다. 같은 초에 여러 회차나 재시도가 발생해도 UUID 정렬로 결과를 추정하지 않습니다. 진행 중·초기화 중에는 409 `RESULT_PENDING`, 종료 기록이 없으면 `{"result":null}`입니다.

```json
{
  "result": {
    "status": "interrupted",
    "session_id": "9b33e0ea-9a27-4e46-b287-02706c31f705",
    "lease_id": "a5b69c21-7ed1-4e5e-bc2f-49092f00efce",
    "reason": "USER_ENDED",
    "scoring_pending": false,
    "answer_status": "not_submitted",
    "game_result": null
  }
}
```

위는 최종 답안을 제출하지 않고 종료한 예시입니다. 최종 제출·복원 성공이면 `status: completed`, `answer_status: submitted`이며 `game_result`에 저장된 submission을 포함합니다. 복원 실패는 `reset_failed`를 유지하면서 이미 저장된 `game_result`를 보존합니다. 채점은 동기 처리하므로 `scoring_pending`은 false이며, 미제출은 `answer_status`로 구분합니다. 미제출에 임의의 0점·완료 결과를 만들지 않습니다.

## VM 최종 답안과 본인 결과

참가자는 VM 안내 도구에서 진행한 뒤 결과표에서 최종 답안 전체를 제출합니다. 웹에서 발급한 일회용 코드를 C# 호스트가 claim하고, 회차 전용 Bearer로 `POST /api/session/answers`를 호출합니다. 네이티브 요청에 브라우저 쿠키를 복사하지 않으며, 제출 토큰을 세션 종료·화면 제어·결과 조회 인증으로 사용하지 않습니다.

10개 문제와 28번 최종 결정을 엄격하게 검증하고 서버가 최대 100점과 결말을 계산합니다. `GET /api/session/answers`는 수명 관리 결과와 별도로 ACTIVE 중에도 본인 회차의 저장 여부를 확인할 수 있습니다. 최초 저장은 201, 같은 토큰·키·정규화 본문의 재전송은 최초 커밋 후 120초 동안 같은 receipt와 200을 반환합니다. 제출은 체험 시간을 연장하거나 VM을 자동 종료하지 않습니다.

답안·receipt는 원래 참가자 인증 만료 시각과 120초 receipt 창 중 늦은 시각까지 보관하고, 정리 작업이 만료 데이터를 제거합니다. 실제 선택 ID·요청/응답 필드·권한·재전송·보관·오류·남은 UI/EXE 연동은 [최종 답안 제출 안내](answer-submission.md)를 따릅니다. 자유 서술 설문·개인 입력 원문·자동 VM 행동 관측은 이 계약에 포함하지 않습니다.

## 내부 화면 인증: Nginx → 백엔드

`GET /internal/desktop-auth`는 선택적인 Nginx 인증 하위 요청 계약입니다. 기본 Pages 경로의 FastAPI WebSocket은 내부 하위 요청 없이 같은 검증을 직접 수행합니다.

| 헤더 | 전달할 값 |
| --- | --- |
| `X-Internal-Auth` | 서버에만 보관한 `INTERNAL_AUTH_TOKEN`과 같은 값 |
| `Origin` | 원래 브라우저 WebSocket 요청의 Origin |
| `Cookie` | 원래 브라우저 요청의 참가자 쿠키 |
| `X-Original-URI` | `/ws/desktop?lease_id=<UUID>` 형태의 원래 요청 URI |

`INTERNAL_AUTH_TOKEN`이 비어 있으면 항상 403으로 거부합니다. 설정할 때는 공백·제어 문자 없는 최소 32자의 표시 가능한 ASCII로 이루어진 충분히 무작위인 값을 사용하고 프록시와 백엔드에만 보관합니다. 원본 URI는 256자 이내이며 정확한 경로와 단일 `lease_id` 쿼리만 허용합니다.

- `204`: 신뢰 프록시, Origin, 참가자 인증, 현재 ACTIVE 사용권 소유권과 만료 검사를 모두 통과.
- `401`: 브라우저 인증이 없거나 무효·만료.
- `403`: 내부 토큰·Origin·URI가 잘못되었거나, 다른 소유자·과거 사용권·준비 중·비활성·만료.

DB 조회가 잠금 때문에 지연되어도 요청 시작 시각만으로 허가하지 않습니다. 조회를 끝낸 시점에 참가자와 사용권의 만료를 다시 검사합니다.

배포 시 Nginx 인증 location을 `internal`로 두고, 외부 `/internal/*` 경로는 노출하지 않습니다. Nginx는 외부에서 받은 `X-Internal-Auth`와 `X-Original-URI`를 신뢰하지 말고 위 서버 값과 실제 요청 URI로 덮어써야 합니다. 백엔드 직접 포트도 신뢰 프록시의 사설 접근만 허용합니다. 실제 Nginx 배포 구성은 #15에서 연결합니다.

이 내부 인증 API만으로 이미 연결된 외부 중계기를 종료할 수는 없습니다. 기본 FastAPI WebSocket 경로는 서버 레지스트리가 중복 연결·종료·만료를 직접 정리합니다. 다른 중계기를 배포한다면 같은 종료·완료 확인을 통합해야 합니다.

## 공통 오류

```json
{"error": {"code": "VM_BUSY", "message": "다른 참가자가 체험 중입니다."}}
```

UI는 `message` 문구 대신 HTTP 상태와 `error.code`로 분기합니다.

| 상태 | 코드 | 의미 |
| --- | --- | --- |
| 401 | `AUTH_REQUIRED`, `SUBMISSION_AUTH_REQUIRED` | 참가자 쿠키 또는 네이티브 제출 권한이 없거나 무효·만료 |
| 403 | `ORIGIN_FORBIDDEN`, `CSRF_INVALID` | 요청 출처 또는 CSRF 검증 실패 |
| 403 | `DESKTOP_FORBIDDEN`, `SESSION_FORBIDDEN` | 화면 접근 또는 종료 사용권 소유 검증 실패 |
| 404 / 405 | `NOT_FOUND` / `METHOD_NOT_ALLOWED` | 경로/메서드 없음. 405는 Allow 헤더 유지 |
| 409 | `VM_BUSY`, `VM_NOT_READY`, `DESKTOP_NOT_READY` | 점유 중 또는 VM/화면 준비 미완료 |
| 409 | `IDEMPOTENCY_CONFLICT`, `STALE_REQUEST`, `SESSION_EXPIRED`, `SESSION_NOT_ACTIVE` | 시작·종료 요청 재사용 불가 |
| 409 | `RESULT_PENDING` | 체험 또는 초기화 진행 중 |
| 409 | `CONTRACT_NOT_PINNED`, `CONTRACT_VERSION_MISMATCH`, `RESULT_ALREADY_SUBMITTED` | 답안 회차 버전·최종 제출 조건 미충족 |
| 403 / 404 | `PAIRING_INVALID` / `SESSION_NOT_FOUND` | 연결 코드 사용 불가 또는 본인 결과 조회 대상 없음 |
| 413 / 429 | `PAYLOAD_TOO_LARGE` / `RATE_LIMITED` | 답안 본문 크기 또는 코드 발급·claim 시도 제한 초과 |
| 422 | `VALIDATION_ERROR`, `INVALID_SCENARIO`, `IDEMPOTENCY_KEY_REQUIRED` | 본문·시나리오·시작 키 형식 오류 |
| 500 | `INTERNAL_ERROR` | 상세를 숨긴 서버 오류 |
| 503 | `DATABASE_NOT_READY`, `DATABASE_UNAVAILABLE` | DB 준비 실패 또는 잠금 등 일시 사용 불가 |

## 호스트 에이전트 내부 API — #6 구현

호스트 에이전트는 Windows VMware 호스트의 별도 사설/루프백 HTTP 프로세스입니다. **모든 요청**에 `Authorization: Bearer <HOST_AGENT_TOKEN>`이 필요하며, 토큰은 충분히 무작위인 32자 이상의 공백 없는 표시 가능 ASCII입니다. 네트워크·방화벽에서도 지정 백엔드만 에이전트 포트에 접근하도록 제한합니다. 브라우저에 직접 공개하지 않습니다. 모든 응답은 `Cache-Control: no-store`이며 오류는 `{"error":{"code":"...","message":"..."}}` 형식입니다.

| 메서드 | 경로 | 응답 |
| --- | --- | --- |
| GET | `/internal/health` | 200: `ok`, `vm_running`, `vnc_ready`, `app_ready`, `vm_ready` 불리언 |
| POST | `/internal/vm/reset` | 본문 `{"operation_id":"reset_0001"}`. 새 ID는 202, 같은 ID는 기존 작업을 200으로 반환 |
| GET | `/internal/operations/{operation_id}` | 200: 작업의 `operation_id`, `status`, `ready`, 실패 시 `error` |

`GET /internal/health`의 `vm_ready`는 **조회 시점**의 VM 전원, 고정 VM 소유 VNC 리스너, 게스트 앱 준비 응답을 합친 값입니다. 특정 초기화의 `clean` 복원이 끝났다는 뜻은 아닙니다. #7 백엔드는 다음 참가자에게 VM을 배정하기 전에 자신이 요청한 `operation_id`의 `GET /internal/operations/{operation_id}`에서 `status: SUCCEEDED`와 `ready: true`를 확인해야 합니다. 백엔드의 `/api/ready`는 DB 준비 확인이며, 호스트 에이전트의 `VM_READY_URL`에 지정할 게스트 앱 준비 URL과 다릅니다.

작업 ID는 `[A-Za-z0-9_-]{8,128}`이며, `PENDING`·`RUNNING`·`SUCCEEDED`·`FAILED` 중 하나입니다. 같은 ID 재요청은 재실행하지 않고 저장된 상태를 반환합니다. 다른 ID가 진행 중이면 409 `RESET_BUSY`, 형식은 맞지만 없는 ID 조회는 404 `OPERATION_NOT_FOUND`입니다. POST 본문의 ID와 GET 경로의 ID가 형식에 맞지 않으면 모두 400 `INVALID_OPERATION_ID`입니다. POST JSON 본문은 1~2,048바이트여야 합니다. 빈 본문·잘못된 JSON은 400 `INVALID_REQUEST`, 2,048바이트 초과는 413 `INVALID_REQUEST`입니다. 인증 누락·오류는 401 `UNAUTHORIZED`입니다. `vmrun` 실패·타임아웃, VNC 클라이언트 잔존, 준비 시간 초과는 작업을 `FAILED`로 기록하고 고정된 오류 코드(`VMRUN_FAILED`, `VMRUN_TIMEOUT`, `VNC_CLIENTS_ACTIVE`, `READY_TIMEOUT` 등)로 백엔드가 식별할 수 있게 합니다. 초기화 전 VNC 검사에서는 실제 활성 연결을 `VNC_CLIENTS_ACTIVE`, TCP 상태 조회 실패를 `VNC_PROBE_UNAVAILABLE`, 리스너가 고정 VM 소유임을 증명하지 못한 경우를 `VNC_OWNER_UNVERIFIED`로 구분합니다. VM 전원·고정 VM 소유 VNC 리스너·게스트 앱의 준비 응답이 모두 확인된 경우에만 `SUCCEEDED`와 `ready: true`를 반환합니다.

최종 작업 상태를 SQLite에 저장하지 못하면 VM 복원을 반복하지 않고 저장만 제한적으로 재시도합니다. DB가 계속 사용 불가이면 초기화·작업 조회는 503 `JOURNAL_UNAVAILABLE`을 반환합니다. DB가 복구되고 워커가 없을 때 다음 요청에서 작업자 없이 남은 `PENDING`·`RUNNING`을 `FAILED`/`JOURNAL_WRITE_FAILED`로 정리합니다. 초기 `RUNNING` 저장에 실패했지만 최종 상태 저장이 가능하면 해당 작업은 `FAILED`/`JOURNAL_UNAVAILABLE`로 조회됩니다. 에이전트를 재시작해 복구한 작업은 `FAILED`/`AGENT_RESTARTED`입니다.

VMX 경로·스냅샷·명령·준비 확인 URL은 호스트 환경에서 고정하며 요청 본문에서 받지 않습니다. 에이전트가 브라우저용 사용권 DB를 직접 바꾸지는 않습니다. 백엔드 수명 관리가 작업을 조회하고 성공·준비를 확인해 VM을 `READY`/`ACTIVE`로 전환합니다.

## 후속 범위

#12의 웹 연결 코드·결과 UI와 #14의 C# claim·전송·제출 후 동결을 연결합니다. 실제 VMware·게스트 앱·Pages/Funnel 환경의 입력 제거·종료·복원·연속 체험 검증, #26 격리 확인은 별도로 진행합니다. 최종 답안 평가는 안내 화면의 명시적 선택에만 근거하며 실제 VM 행동을 자동으로 관측·채점했다고 표시하지 않습니다.
