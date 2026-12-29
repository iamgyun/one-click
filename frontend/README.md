# ONECLICK 프론트엔드

ONECLICK의 보안 체험을 소개하는 웹 화면입니다. React와 Vite를 사용하며 디자인과 프론트엔드는 @HuminKang이 담당합니다. [관련 이슈](https://github.com/taehyeon-git/one-click/issues/2)

## 시작 화면

체험 소개, 모의 상황 안내, 시작 버튼과 세 단계의 진행 방식을 한 화면에서 볼 수 있습니다. 어두운 배경과 Noto Sans KR 글꼴을 사용하며, PC와 모바일 화면 너비에 맞춰 배치가 바뀝니다.

헤더에서 영어와 한국어를 선택할 수 있습니다. 언어 메뉴는 키보드로도 조작할 수 있고, 선택한 언어는 브라우저에 저장됩니다. 기본 언어는 영어입니다.

## 체험 화면

현재 보고서 XOR 체험에서는 `체험 시작하기`를 누르면 바로 체험 화면(`/#experience`)으로 이동합니다. 이 VM에는 키 입력 기록 기능이 확인되지 않았으므로 키 입력 수집 동의를 표시하지 않습니다. 왼쪽 위 ONECLICK 로고나 `홈으로 돌아가기`를 누르면 시작 화면으로 돌아갑니다.

체험 화면은 [팀원 포크의 프론트엔드](https://github.com/iamgyun/one-click/tree/cd9a9b84832b4170317c3871e4ef7c0ca50df0f2/frontend/src/experience)를 기반으로 합니다. 기본 설정에서는 `VM 체험 시작`을 누르면 바로 세션 시작을 요청합니다. 실제 체험에는 같은 출처의 [세션 API](../docs/api.md)와 noVNC용 WebSocket 중계가 필요합니다. 로컬 앱은 팀원 테스트 도메인으로 요청을 보내지 않습니다.

### VM 연동 지점

| 작업 | 프론트엔드 동작 | 관련 코드 |
| --- | --- | --- |
| #6 준비 확인 | 약 4초마다 VM 상태와 내 사용권을 조회합니다. 다른 참가자가 사용 중이면 예약 없이 대기하고, `READY`이면서 배정 가능할 때만 시작할 수 있습니다. 서버 연결 실패 시 **다시 확인**을 표시합니다. | [상태 판정](src/experience/sessionState.js) |
| #4 화면 연결 | `PREPARING` 동안에는 준비 안내를 표시합니다. 내 사용권이 `ACTIVE`이면 서버에 화면 접속을 요청합니다. 입력 기록 체험을 별도로 활성화한 경우에는 해당 동의 후 연결합니다. 승인된 같은 출처의 `/ws/desktop`에 noVNC로 연결해 VM 카드 안에 실제 화면을 표시합니다. | [VM 카드](src/experience/ExperiencePage.jsx) · [noVNC 연결](src/experience/Desktop.jsx) |
| #7 재접속·종료·복원 | 새로고침하면 기존 사용권을 다시 조회하고 서버 시각과 만료 시각으로 남은 시간을 계산합니다. 종료 요청이나 시간 만료 시 화면 연결을 끊고, 복원 중에는 시작 버튼을 숨깁니다. | [세션 관리](src/experience/useSession.js) |

서버가 `RESETTING`을 반환하면 첫 방문자에게는 **VM 연결을 기다리는 중**, 직전 참가자에게는 **VM 복원 중**을 표시합니다. 종료 요청이나 시간 만료 시점부터 현재 탭의 `sessionStorage`에 복원 안내 여부를 저장해, 첫 복원 응답 전에 새로고침해도 두 상황을 구분합니다. 재시작 가능 여부는 서버 응답으로 판단합니다.

새 DB에서는 VM이 `RESETTING`으로 시작합니다. 호스트 준비 확인, 화면 중계, 종료·자동 복원 및 결과 API는 [후속 작업](../docs/api.md)입니다.

### 응답이 늦거나 누락될 때

- **남은 시간**은 `/api/session/current` 응답을 받은 시점의 서버 시각으로 계산합니다. 같은 사용권과 만료 시각에서는 늦은 응답이 시간을 늘리거나 만료된 체험을 다시 활성화하지 않습니다.
- **시작 요청**의 배정 여부가 불확실하면 같은 요청 키로 재시도합니다. 시작 응답이나 내 사용권 재조회로 배정을 확인하면 키를 지워 다음 체험에 재사용하지 않습니다.
- **결과 조회**는 VM 상태와 별도로 진행합니다. 결과를 기다리는 동안에도 사용권 종료와 VM 오류를 바로 반영합니다. 결과 조회만 실패하면 확인 불가 안내를 표시하고 재조회합니다. VM이 배정 가능하면 시작할 수 있지만, VM 상태나 내 사용권을 확인할 수 없으면 시작을 막습니다. 결과 API가 없거나 처리 중이면 기록 완료로 표시하지 않습니다.

### 화면 배치와 동의

VM 화면은 PC에서 16:9(최소 높이 360px), 767px 이하에서 카드 너비에 맞춘 4:3으로 배치합니다. 실습 안내는 PC에서 VM 카드 상단에, 모바일에서 조작 패널에 표시합니다. noVNC가 화면 전체를 비율에 맞춰 축소하고, 타이머와 조작 버튼은 화면 밖에 둡니다. 모바일 주요 버튼은 전체 너비, 최소 높이 44px입니다. 상태별 문구와 터치 안내는 [번역 파일](src/shared/translations.js), 색상·간격·글꼴·포커스 기준은 [체험 스타일](src/experience/styles.css)에서 관리합니다.

키 입력 기록 체험이 실제 VM에 설치되고 수집·삭제 절차를 검증한 운영 환경에서만 `VITE_INPUT_RECORDING_ENABLED=true`로 빌드합니다. 이 값이 없거나 정확히 `true`가 아니면 키 입력 기록 동의 화면을 표시하지 않습니다. 이는 공개 빌드 옵션이며 비밀값을 넣지 않습니다. Pages에서는 환경 변수를 변경한 뒤 다시 빌드해야 합니다.

입력 기록 체험을 활성화했을 때 동의 상태는 현재 탭의 `sessionStorage`에 유지하여 새로고침하면 다시 묻지 않습니다. VM 연결 동의는 해당 `lease_id`에만 적용하며, 다른 체험에는 재사용하지 않습니다. 홈 복귀·진입 동의 거부 시 두 동의를 초기화하고, VM 종료·현재 세션 종료 확인 시에는 VM 연결 동의를 초기화합니다. 새 동의창의 체크박스는 항상 미선택으로 시작합니다. 브라우저 저장소를 사용할 수 없으면 메모리에서만 유지하여 새로고침 시 다시 확인합니다. 동의 범위·내용 변경 시 [탭 세션 관리 파일](src/shared/tabSession.js)의 저장 키 버전도 변경합니다.

입력 기록 체험에서 `동의하지 않음`이나 Escape로 안내를 닫을 수 있습니다. 이 구현은 동의 화면과 프론트엔드 진입 제어 범위이며, 서버 측 동의 저장·입력 수집 중지·종료 후 기록 삭제는 연동되어 있지 않습니다. 안내의 보유기간을 실제 운영에서 보장하려면 서버·VM 쪽 구현과 검증이 필요합니다.

## 로컬 실행

Node.js 20.19 이상(20.x) 또는 22.12 이상과 npm이 필요합니다. 저장소 루트에서 아래 명령을 실행하면 `package-lock.json`에 맞춰 패키지를 설치하고 개발 서버를 엽니다.

```bash
cd frontend
npm ci
npm run dev
```

기본 포트는 5173입니다. TEST가 5173을 쓰면 본 프로젝트는 [5174](http://127.0.0.1:5174/)에서 실행합니다. Vite가 `/api/`와 `/ws/desktop` 요청을 127.0.0.1:8000으로 전달합니다. [백엔드 설치 및 DB 준비](../backend/README.md) 후 터미널 두 개에서 각각 실행합니다.

```bash
# backend/ (macOS, 로컬 HTTP 전용)
PUBLIC_ORIGIN=http://127.0.0.1:5174 COOKIE_SECURE=false .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000

# frontend/
./node_modules/.bin/vite --host 127.0.0.1 --port 5174 --strictPort
```

다른 포트를 사용하면 백엔드의 `PUBLIC_ORIGIN`도 접속 주소와 일치시킵니다.

## 빌드 및 미리보기

`frontend/` 폴더에서 실행합니다.

```bash
node --test tests/experience.test.mjs tests/useSession.test.mjs
npm run build
npm run preview
```

빌드 결과는 `frontend/dist/`에 생성됩니다. [빌드 미리보기](http://127.0.0.1:4173/)

## CI

`frontend/` 또는 [프론트엔드 워크플로](../.github/workflows/frontend.yml)가 바뀐 PR과 `main` 푸시에서 GitHub Actions가 실행됩니다. Ubuntu와 Windows에서 각각 Node.js 26으로 `npm ci` → 세션 테스트 → `npm run build` 순서로 실행합니다. 세션 테스트는 모의 API와 가상 시계를 사용하므로 실제 VM이나 백엔드가 필요하지 않습니다.

## 폴더 구조

- [`src/shared/home/`](src/shared/home/) — 공통 시작 화면과 스타일
- [`ExperiencePage.jsx`](src/experience/ExperiencePage.jsx) — 체험 화면과 상태별 버튼
- [`useSession.js`](src/experience/useSession.js), [`sessionApi.js`](src/experience/sessionApi.js) — 세션 갱신, 타이머, 시작·종료 요청 및 응답 검증
- [`Desktop.jsx`](src/experience/Desktop.jsx) — VM 화면에 연결할 때 noVNC를 불러오고 연결과 재시도를 관리
- [`src/shared/LanguageSwitcher.jsx`](src/shared/LanguageSwitcher.jsx), [`src/shared/translations.js`](src/shared/translations.js) — 언어 선택과 번역
- [`src/pc/home/`](src/pc/home/), [`src/mobile/home/`](src/mobile/home/) — 화면 너비별 시작 화면 스타일. 모바일 스타일은 767px 이하에서 적용됩니다.

## Cloudflare Pages 연결

이 포크는 [`functions/`](functions/)에서 같은 출처의 `/api/*`와 `/ws/desktop` 요청을 체험 서버로 중계합니다. Pages 프로젝트의 Root directory는 `frontend`, Build command는 `npm run build`, Output directory는 `dist`입니다. Production 환경의 `UPSTREAM_ORIGIN`과 `ORIGIN_SHARED_SECRET`은 서버 쪽 값과 맞춰야 하며, `VITE_*` 변수에는 비밀을 넣지 않습니다. 실제 VM 연결 전에는 [Pages VM 배포 절차](../docs/pages-vm-deployment.md)에서 호스트 에이전트, WSL 중계, Pages 함수의 순서로 확인합니다.
