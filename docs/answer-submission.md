# VM 안내 도구의 최종 답안 제출

#13은 [#9에서 정한 계약](https://github.com/taehyeon-git/one-click/issues/9)에 따라 VM 안내 도구의 최종 선택을 저장하고 서버에서 채점합니다. 참가자는 휴대폰에서 문제를 다시 풀지 않습니다. 웹은 본인 회차의 연결 코드를 발급하고 결과를 조회하며, VM의 C# 호스트는 그 코드를 교환한 회차 전용 토큰으로 답안을 제출합니다.

기준 콘텐츠는 PR #25의 고정 커밋 `db494c64629e6af32d8e49f49ca586cc0910e119`입니다. [공유 카탈로그](../scenarios/contracts/incident-response.v1.json)와 `backend/app/game_contract.py`가 `incident-response.v1`의 문제·선택·정답·결말을 고정합니다. 실제 배포와 EXE 전송은 별도 연동 대상이며, 이 API 구현만으로 실제 VMware 행동이나 데이터 제거를 검증한 것은 아닙니다.

## 네 개의 경로

| 메서드·경로 | 호출자·인증 | 성공 응답 |
| --- | --- | --- |
| `POST /api/session/answer-pairings` | 소유 웹: HttpOnly 참가자 쿠키 + 정확한 Origin + `X-CSRF-Token` | 201: 새 연결 코드 |
| `POST /api/session/answer-pairings/claim` | EXE C#: 연결 코드 | 200: 회차 전용 `submission_token` |
| `POST /api/session/answers` | EXE C#: `Authorization: Bearer …` + `Idempotency-Key` | 201: 최초 저장, 200: 같은 최종 요청의 receipt |
| `GET /api/session/answers?session_id=<UUID>` | 소유 웹: 참가자 쿠키 | 200: 본인 `submission` 또는 미제출 `null` |

네이티브 claim·제출에는 브라우저 쿠키나 CSRF를 전달하지 않습니다. 쿠키를 Bearer의 대체 인증으로 허용하지 않습니다. 네이티브 요청과 GET answers에 Origin 헤더가 있다면 공개 Origin과 정확히 일치해야 합니다. 웹 전용 발급·조회에는 참가자 소유권 검사를 적용하며, 다른 참가자의 조회 대상은 404 `SESSION_NOT_FOUND`입니다. 코드·토큰은 URL에 넣지 않습니다.

공개 경로는 Pages를 거쳐 같은 HTTPS origin의 백엔드로 전달합니다. Pages는 위 경로를 허용 목록에 추가하고, 외부 `Authorization`을 정확한 answers POST에만 전달합니다. `ORIGIN_SHARED_SECRET`은 Pages→FastAPI 사이에서만 주입합니다. EXE에 이 secret, `HOST_AGENT_TOKEN`, VNC 암호를 넣지 않으며 기존 웹 API의 Origin/CSRF 검사를 완화하지 않습니다. 응답은 `Cache-Control: no-store`입니다.

## 코드 발급과 claim

코드 발급 본문은 다음 세 필드만 받습니다. 유효한 현재 `ACTIVE` 회차여야 합니다.

```json
{
  "session_id": "11111111-1111-4111-8111-111111111111",
  "lease_id": "22222222-2222-4222-8222-222222222222",
  "contract_version": "incident-response.v1"
}
```

201 응답 필드는 `pairing_id`, `pairing_code`, `pairing_expires_at`, `session_id`, `lease_id`, `contract_version`입니다. 코드는 안전한 난수로 생성한 12자 Crockford Base32이며 문자 집합은 `0123456789ABCDEFGHJKMNPQRSTVWXYZ`입니다. 예를 들어 `7K2MX9Q4RC6D`를 `7K2M-X9Q4-RC6D`로 표시할 수 있습니다. claim은 앞뒤 공백 제거·대문자 변환·하이픈 제거 후 정확한 12자를 검사합니다. `I`, `L`, `O`, `U`를 다른 문자로 추측해 바꾸지 않습니다.

코드는 `min(발급 후 120초, 회차 expires_at)`까지 한 번만 claim할 수 있습니다. 코드 발급 응답을 잃었거나 EXE 재시작으로 토큰을 잃으면 웹에서 명시적으로 재발급합니다. 재발급은 해당 회차의 이전 미사용 코드와 미제출 토큰을 폐기합니다. 이미 최종 제출한 회차에는 발급하지 않습니다.

```json
{"pairing_code": "7K2MX9Q4RC6D"}
```

claim 성공 응답은 다음 형태입니다. 아래 값들은 설명용 예시입니다.

```json
{
  "submission_token": "<해당 회차 전용 토큰>",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "lease_id": "22222222-2222-4222-8222-222222222222",
  "contract_version": "incident-response.v1",
  "expires_at": "2026-12-30T14:20:00Z"
}
```

토큰의 최초 제출 기한은 회차와 참가자 인증의 만료 시각 중 이른 시각입니다. claim이 성공해도 전체 제한 시간·재접속 기한을 연장하지 않습니다. 토큰은 해당 회차의 answers POST만 허용하며 세션 생성·종료·연장·화면 제어·결과 조회 권한은 없습니다. 서버는 코드·토큰 원문을 재조회해 주지 않고 digest만 저장합니다. EXE는 토큰을 C# 프로세스 메모리에만 보관하며 WebView JS, 파일, localStorage, 로그에 노출하지 않습니다.

코드 발급은 회차별 최근 60초에 3회, 형식이 유효한 claim은 서버 전체 UTC 분당 30회로 제한합니다. 성공·실패 claim 모두 DB의 시도 예산을 사용합니다. 한도 초과는 429 `RATE_LIMITED`입니다. 형식은 맞지만 코드가 없거나 만료·소비·폐기된 경우는 같은 403 `PAIRING_INVALID`로 응답합니다. 동시 claim은 한 요청만 성공합니다.

## 고정 ID와 제출 본문

`contract_version`은 `incident-response.v1`, `scenario_id`는 `incident-response`입니다. `stage_id`와 문제 ID는 두 자리 장면 문자열을 사용하며, 선택 ID는 버전 안에서 의미가 고정된 정수입니다. 번역·표시 순서가 바뀌어도 ID 의미를 유지합니다. 의미나 채점 규칙 변경은 새 계약 버전입니다.

| 채점 영역 | 문제 ID | 정답 |
| --- | --- | --- |
| `account_protection` | `11`, `12`, `13`, `14`, `15` | 각각 `[2]`, `[1]`, `[2]`, `[2]`, `[0]` |
| `ransomware_response` | `18`, `22`, `23`, `25`, `26` | 각각 `[0]`, `[0,1,2]`, `[2]`, `[1]`, `[2]` |

단일 선택은 0~2 중 하나를 담은 배열입니다. `22`는 실제 선택한 항목 ID를 보내며 `0=유선망`, `1=와이파이`, `2=실험용 외장 저장장치`, `3=모니터`입니다. 정답은 정확한 집합 `{0,1,2}`이며 순서는 무관합니다. 현재 안내 도구의 `options` 결과 분류 인덱스 대신 `selected` 항목 목록을 사용합니다.

`final_choice`는 `{"28":[0]}`(원고 제출) 또는 `{"28":[1]}`(기한 연장)입니다. 28번에는 배점이 없습니다. 그 외 안내·돌림판·후일담·복습 화면은 답안에 넣지 않습니다.

다음 본문은 23번만 오답인 예시입니다. 헤더는 `Authorization: Bearer <submission_token>`, `Content-Type: application/json`, 단일 `Idempotency-Key`를 사용합니다. 키는 1~128자 `[A-Za-z0-9._:-]` 형식이며 UUID 문자열을 사용할 수 있습니다.

```json
{
  "contract_version": "incident-response.v1",
  "scenario_id": "incident-response",
  "session_id": "11111111-1111-4111-8111-111111111111",
  "lease_id": "22222222-2222-4222-8222-222222222222",
  "answers": {
    "11": [2], "12": [1], "13": [2], "14": [2], "15": [0],
    "18": [0], "22": [0, 1, 2], "23": [0], "25": [1], "26": [2]
  },
  "final_choice": {"28": [0]}
}
```

`answers`는 정확히 위 10개 키를 포함해야 합니다. 누락·알 수 없는 문제/선택·중복 JSON 키·추가 필드·빈 배열·중복 선택을 거부합니다. 22는 서로 다른 0~3 정수 1~4개, 나머지 문항은 정수 하나입니다. 문자열 숫자·실수·boolean을 정수로 변환하지 않습니다. 최종 본문은 최대 8 KiB, 발급·claim은 최대 2 KiB입니다. 클라이언트 점수·정오·결말·선택 문구·원문 입력·클라이언트 시각을 보내면 거부합니다.

## 서버 채점과 저장 결과

각 문제는 정답 10점, 오답 0점이며 부분 점수는 없습니다. 두 영역은 각 50점, 총 100점입니다. 서버가 고정 카탈로그로 계산하고 회차별 최종 결과 하나만 저장합니다. DB 쓰기 잠금을 얻은 뒤 현재 ACTIVE 포인터·session/lease·소유자·고정 버전·참가자 인증·절대 만료·재접속 기한을 재검사합니다. 종료·만료가 먼저 확정됐다면 새 제출은 실패합니다.

결말은 총점과 별개입니다.

| 우선순위 | 조건 | `ending_id` | `ending_stage_id` |
| --- | --- | --- | --- |
| 1 | 28에서 연장 선택 | `END_05` | `33` |
| 2 | 제출 선택, 26 오답 | `END_03` | `31` |
| 3 | 제출 선택, 26 정답·14 오답 | `END_04` | `32` |
| 4 | 제출 선택, 26·14·23 정답 | `END_01` | `29` |
| 5 | 제출 선택, 26·14 정답·23 오답 | `END_02` | `30` |

19번 난수와 20/21번 연출은 점수·결말에 포함하지 않습니다. 위 요청의 서버 결과는 계정 보호 50점·대응 40점·총 90점, `END_02`/`30`입니다.

저장·재전송·조회 응답은 `{"submission": {...}}`입니다. 미제출 본인 회차의 GET은 `{"submission": null}`입니다. 저장된 `submission`의 필드는 다음과 같습니다.

| 필드 | 값/의미 |
| --- | --- |
| `submission_id`, `session_id`, `lease_id` | 서버 발급 UUID |
| `contract_version` | 회차에 고정된 `incident-response.v1` |
| `status`, `source` | `submitted`, `guide_choices` |
| `submitted_at` | 서버 UTC ISO 8601 시각 |
| `score` | `account_protection`, `ransomware_response`, `total`, `max`(100) |
| `ending_id`, `ending_stage_id` | 서버가 판정한 결말 |
| `answers`, `final_choice` | 키와 선택 배열을 정렬한 최종 답안 |
| `question_results` | 10개 문제별 `selected`, `correct`, `points`, `max_points`(10) |

## 최종 확정과 응답 유실

제출 전에는 안내 도구에서 이전 장면으로 돌아가 해당 장면부터 이후의 답안을 지울 수 있습니다. 서버에 보내는 것은 10문항과 28번 결정이 완성된 마지막 snapshot 하나입니다. 전송을 시작하면 답안과 키를 고정하고 변경을 막습니다. 제출 성공 후에는 서버 결과를 바꾸지 않으며 결과표·복습은 읽기 전용입니다. 새 채점 회차는 체험 종료·VM 복원 뒤 새 session/lease에서 시작합니다.

서버는 답안·점수·결말·제출 시각·멱등성 기록을 한 트랜잭션으로 확정합니다. 같은 토큰·같은 키·같은 정규화 본문은 같은 immutable receipt를 반환합니다. JSON 키 순서와 선택 배열 순서만 다른 것은 같은 본문입니다. 같은 키의 다른 유효 본문은 409 `IDEMPOTENCY_CONFLICT`, 확정 회차의 다른 키는 409 `RESULT_ALREADY_SUBMITTED`입니다.

새 코드 발급·claim·최초 제출은 화면 제어와 같은 공통 사용권 검사를 통과해야 합니다. 연결 중에는 서버에 설정한 `HEARTBEAT_TIMEOUT_SECONDS`, 연결 종료가 기록된 뒤에는 기존 `disconnect_deadline`을 적용하며 참가자 인증과 체험의 절대 만료도 함께 확인합니다. 발급·claim·제출·조회는 heartbeat나 사용권 기한을 갱신하지 않습니다. 정리 작업도 같은 서버 설정으로 미제출 권한을 판단합니다.

응답을 잃었으면 **같은 토큰·키·snapshot**으로만 재전송합니다. 최초 커밋 후 120초 동안은 VM 종료·복원·다음 참가자 배정 뒤에도 그 receipt만 다시 받을 수 있습니다. 새 답안을 저장하거나 다른 회차에 접근하는 권한은 아닙니다. 창을 넘겼거나 토큰을 잃으면 소유 웹의 GET answers로 저장 여부를 확인합니다. 다른 키로 추측 제출하지 않습니다.

답안 제출은 VM 종료·복원을 자동 실행하지 않습니다. 웹이 저장 결과를 확인한 뒤 기존 `POST /api/session/end`를 제공합니다. 참가자가 종료하지 않아도 기존 제한 시간·재접속 유예가 적용됩니다. 최종 제출 없이 끝난 회차에는 임의의 0점·완료 결과를 만들지 않습니다. 복원 실패도 이미 저장한 점수를 삭제하지 않습니다.

## 수명 관리 결과와 보관

`GET /api/session/result`의 진행·복원 중 409 `RESULT_PENDING`은 유지합니다. 복원이 끝난 최신 회차에는 `answer_status`(`submitted`/`not_submitted`)와 `game_result`(저장된 submission 또는 `null`)를 함께 제공합니다. 답안 저장과 복원이 성공하면 `completed`, 미제출 회차는 `interrupted`, 복원 실패는 `reset_failed`입니다. 채점은 동기 처리하므로 `scoring_pending: false`이며, 미제출 여부는 `answer_status`로 구분합니다. 복원 상태와 점수 존재를 같은 조건으로 판단하지 않습니다.

원래 참가자 인증이 유효한 동안 본인의 과거 회차도 GET answers로 조회할 수 있습니다. 답안·receipt의 삭제 기한은 `max(원래 BrowserSession.expires_at, 최초 제출 + 120초)`입니다. 참가자 인증이 끝나면 웹 조회 권한도 끝나며, 남은 receipt 재응답 예외만 적용합니다. 정리 작업은 앱 시작 시와 실행 중 60초 간격으로 만료 결과를 삭제합니다. 조회·제출 재시도는 보관 기한을 연장하지 않습니다.

코드 digest는 소비·폐기·만료 후 제거하고, 제출 토큰 digest는 성공 후 120초 receipt 창이 끝나면 제거합니다. 무효화된 미제출 연결 행과 오래된 claim 시도 창도 정리합니다. 이 정책은 #13의 새 답안·연결 데이터에 적용하며, 기존 수명 관리 기록 전체를 삭제한다는 의미는 아닙니다.

## 마이그레이션과 오류

배포 전 `backend/`에서 `uv run --locked alembic upgrade head`로 `0005_answers`를 적용합니다. 순서는 `0003_lifecycle → 0004_desktop_heartbeat → 0005_answers`입니다. #33의 heartbeat revision이 이미 적용된 DB도 같은 명령으로 진행하며 기존 heartbeat·사용권 상태를 보존합니다. API가 자동으로 마이그레이션하지 않습니다. 새 체험은 생성 시 계약 버전을 고정합니다. 기존 체험의 `contract_version`은 `null`로 보존하며 409 `CONTRACT_NOT_PINNED`로 코드 발급을 거부합니다. 기존 회차를 임의로 새 콘텐츠 버전에 연결하지 않고 종료·복원 후 새 체험에서 시작합니다. 다른 버전·시나리오는 409 `CONTRACT_VERSION_MISMATCH`입니다.

| 상태 | 주요 코드 | 의미 |
| --- | --- | --- |
| 401 | `AUTH_REQUIRED`, `SUBMISSION_AUTH_REQUIRED` | 웹 인증 또는 네이티브 제출 권한 실패 |
| 403 | `ORIGIN_FORBIDDEN`, `CSRF_INVALID`, `SESSION_FORBIDDEN`, `PAIRING_INVALID` | 웹 보안 조건·회차 연결·코드 검증 실패 |
| 404 | `SESSION_NOT_FOUND` | 없는/다른 참가자의 조회 대상 |
| 409 | `CONTRACT_NOT_PINNED`, `CONTRACT_VERSION_MISMATCH`, `SESSION_NOT_ACTIVE`, `SESSION_EXPIRED` | 현재 회차·버전·수명 조건 미충족 |
| 409 | `IDEMPOTENCY_CONFLICT`, `RESULT_ALREADY_SUBMITTED` | 기존 제출을 변경하거나 새 키로 재제출 |
| 413 / 422 | `PAYLOAD_TOO_LARGE` / `VALIDATION_ERROR` | 크기 또는 형식 오류 |
| 429 / 503 | `RATE_LIMITED` / `DATABASE_UNAVAILABLE` | 시도 제한 또는 DB 사용 불가 |

오류는 공통 `{"error":{"code":"...","message":"..."}}` 형식이며 제출값·코드·토큰·SQL·예외 원문을 노출하지 않습니다. DB 저장 실패는 성공으로 표시하지 않습니다.

## 남은 연동과 검증 범위

- #12: 웹 연결 코드 발급/재발급, 본인 결과 조회·서버 점수·종료 UI.
- #14: EXE 코드 입력·claim, C# 메모리 토큰, 고정 내부 WebView 페이지의 답안 DTO 전달, HTTPS 최종 제출·재시도·제출 후 동결.
- #15·#16·#26: 실제 HTTPS 경로·배포 버전·EXE 연결·VM 복원·다음 참가자 데이터 분리·격리 검증.

백엔드 검증에는 임시 DB와 가짜 네이티브 HTTP 클라이언트만 사용합니다. 점수는 안내 화면에서 선택한 응답의 평가이며, 실제 키 입력·문서·검색 기록·연락·송금·복구 행동을 관측했다는 뜻이 아닙니다. 자유 서술 설문이나 추가 채점 항목은 v1에 포함하지 않습니다.
