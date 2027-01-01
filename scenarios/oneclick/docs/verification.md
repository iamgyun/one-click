# ONECLICK 빌드와 검증 기록

**2026-12-30 UTC**에 Windows x64에서 [#25](https://github.com/taehyeon-git/one-click/pull/25) 병합본에 회차 연결과 최종 제출을 추가해 검증했다. Python 3.11, Playwright, Google Chrome과 WebView2 SDK 1.0.3537.50을 사용했다. 실행 안내와 빌드 명령은 [README](../README.md)에 있다.

## 진행 순서

[공통 미션 #9](https://github.com/taehyeon-git/one-click/issues/9)에 따라 가상 논문 확인과 입력 유출 체험, 계정 보호, 옆방의 논문 잠금, 대응과 복원, 제출과 결과 순서로 진행한다. 계정 보호 퀴즈는 11~15번, 랜섬웨어 대응 퀴즈는 18·22·23·25·26번이다. 각 영역은 50점이다.

- 01에서 제공된 가상 논문을 확인한다. 05에서 인터넷이 없으면 검색을 생략할 수 있다.
- 16에서 별도 RansomwareDemo.exe의 가상 잠금을 시작하고 창을 최소화한다. 17에서 가상 report.txt의 잠금 미리보기를 확인한다. 18에서는 실제 소품의 상태와 별개로 극 중 원고가 잠긴 상황을 가정한다.
- 백업을 선택한 정답 화면에는 전체 복구 비율과 유출 위험을 함께 표시한다. 지불 결과는 19~21의 가상 분기다. 24에서는 경고를 중복 표시하지 않는다.
- 22에서 유선망, 와이파이, 실험용 외장 저장장치, 모니터 각각에 선택과 누락에 따른 설명이 표시된다. 원고의 표 7에는 04:17~04:18이 ‘측정값 없음’으로 적혀 있다.
- 34의 후일담 뒤에 결과표와 [예방·대응 수칙](screenshots/06-safety-ko.png)을 확인했다. 복습 화면은 34장면과 10개 채점 문제에 포함되지 않는다.

## 검사 결과

`src/build.py`와 `src/launcher.ps1`로 배포 파일을 생성했다. EXE에 내장된 HTML과 배포 HTML의 SHA-256이 일치했다. WebView2 자체 검사와 [브라우저 검사 8종 및 Windows C# 검사](../README.md#자동-검증-실행)가 모두 종료 코드 0으로 끝났다.

### 이슈 #11 별도 체험 창 (2027-01-01 UTC)

게임 안내 EXE의 장면 16~17을 별도 `RansomwareDemo.exe`를 여는 흐름으로 수정했다. 이전 PR의 게임 EXE 내부 가상 파일 잠금 코드는 제거했다. 체험 창은 같은 폴더의 제공된 `report.txt`만 읽기 전용으로 검증하며, 세 가상 문서를 메모리에서 XOR 255로 잠그고 닫을 때 상태를 비운다. 검은 화면은 체험 창에만 적용된다. 파일 쓰기·Windows 배경 변경·네트워크 연결은 구현하지 않았다.

`build-ransomware-demo.ps1`의 비표시 자체 검사에서 세 문서의 전체 바이트 XOR/복원, 제공된 report.txt의 읽기 전용 확인과 테스트 전후 SHA-256 일치를 확인했다. `package-desktop-demo.ps1`로 `gamestart.exe`, `RansomwareDemo.exe`, `report.txt` 세 파일을 로컬 `build/oneclick/desktop-ready`에 모아 다시 확인했다. 게임 HTML을 다시 빌드하고 WebView2 자체 검사를 통과했으며, 브라우저 회귀 검사 8종(`test_story`, `test_languages`, `test_compact`, `test_backup`, `test_spinner`, `test_review`, `test_safety`, `test_submission`)도 통과했다. 체험 창의 실제 화면 조작과 행사 VM 배치는 아직 검증하지 않았다.

### 회차 연결과 제출

| 검사 | 결과 |
| --- | --- |
| 배포 EXE `--check` | 실제 WebView2에서 회차 연결 클릭 → C#의 미설정 응답 → 오프라인 진행과 0점 시작을 확인했다. 운영 주소를 읽거나 네트워크 요청을 보내지 않는다. |
| Windows 코드 입력창 | 한국어·영어에서 입력 마스킹, 제외 문자 거부, 하이픈·소문자 유효 코드 입력 후 연결 활성화, 입력을 지운 뒤 비활성화, 기본 버튼과 취소 버튼을 확인했다. |
| [test_submission.py](../src/test_submission.py) | 모의 WebView에서 언어별 연결·오류, 되돌린 뒤의 최신 선택, 22의 실제 복수 선택, 28의 두 결정, 중복 클릭, 재시도, 서버 점수와 결말 우선 표시, 제출 후 변경 차단, 일반 브라우저에서 전송 없음 |
| [test_answer_client.ps1](../src/test_answer_client.ps1) | 메모리 내 HTTP 응답으로 코드 교환과 버전 확인, 답안 형식·회차·사용권 검증, 201·200, 409·503, 만료·응답 유실, 동일 본문과 키 재사용, 다른 회차의 결과 거부를 확인했다. |

재연결 검사에서 입력 취소·교환 실패 후의 답안 보존과 다른 회차·사용권 거부를 확인했다. 최초 제출에서 401 `SUBMISSION_AUTH_REQUIRED`를 받으면 웹에서 회차 상태를 먼저 확인하고 진행 중일 때만 새 코드로 연결하라는 안내가 한국어와 영어로 표시된다. 응답 유실 후의 재시도에서 같은 오류가 발생하면 웹 확인만 안내한다. 345×435와 400×554에서 한영 버튼이 모두 보이는지 확인했다.

### 시각 오차와 결과 확정

- 게스트 시계가 서버보다 60초 또는 25초 빠른 상황을 모의했다. 서버가 허용한 연결과 제출은 그대로 진행되고, 서버에서 만료를 반환하면 확정되지 않았다.
- 최초 전송 후 5초가 경과하고 모의 게스트 시계가 120초 앞으로 이동해도 같은 요청을 재시도했다. `Stopwatch` 기준 120초 직전까지 재시도가 가능했고, 120초에 도달하면 추가 전송 없이 웹 확인으로 전환했다.
- 201·200 응답에서 `submitted_at` 누락, 형식 오류, 존재하지 않는 날짜, 시각이나 시간대가 빠진 값을 거부했다. 유효한 UTC 시각을 담은 동일 요청의 응답을 받은 뒤에만 결과가 확정됐다.
- 한국어·영어로 결과표에서 재연결을 취소해도 답안 10개와 28번 결정을 제출할 수 있었다. 임시 결과와 서버 확정 결과가 구분됐고, 독립 HTML에는 웹 제출 상태가 표시되지 않았다.

### [#36](https://github.com/taehyeon-git/one-click/pull/36)과 로컬 연동

백엔드 [`3a256b8`](https://github.com/taehyeon-git/one-click/commit/3a256b80162c49a70a3ef1aa10b20bb9cbcb69d8)의 임시 SQLite DB와 FastAPI 테스트 클라이언트를 사용했다. 별도 테스트 빌드에서 WebView2와 C#을 실행하고 연결 코드 입력을 자동화했다. 네이티브 요청은 네트워크 대신 로컬에서 Pages 프록시 함수와 FastAPI로 전달했다.

1. 웹 회차 코드 발급과 첫 교환 후 [#9 예시](https://github.com/taehyeon-git/one-click/issues/9)로 27개 장면을 진행했다. 결과표에서 **다시 연결**을 취소한 뒤 같은 회차의 새 코드로 연결했다. 선택 10개와 28번 결정이 유지됐다.
2. 최초 저장 응답(201)을 전달하지 않고 같은 요청을 재시도했다. 동일한 제출 결과(200)를 받자 **임시 결과**가 **서버 확정 결과**로 바뀌었다. 본인 조회의 답안·점수 90점·결말 `END_02`·장면 30이 일치했다.
3. 종료와 모의 복원 이후에도 결과는 `completed`, `submitted`, 90점이었다. 배포 EXE에는 테스트용 통신 코드나 예시 코드를 포함하지 않는다.

### 기본 진행과 회귀 검사

| 검사 | 확인 범위 |
| --- | --- |
| launcher.ps1 | WebView2 자체 검사, 작업 표시줄 아이콘, 우측 상단 고정, 제목 표시줄과 테두리 제거, 창 전체를 채우는 안내 화면, 항상 위 꺼짐, 한영 전환, 첫 화면과 11개 자료 |
| 안내 창 종료 (#25 검증 기록) | 숨겨진 테스트 창의 WebView 컨트롤에 Alt+F4 명령을 전달하고 해당 안내 창이 종료되는지 확인했다. |
| test_story.py | 전체 34장면, 회차별 27 또는 29장면, 5개 결말, 0점과 100점, 재추첨과 복습 |
| test_review.py | 10문제 정오 조합 1,024개 × 마지막 선택 2개 × 언어 2개. 총 4,096건에서 예상 점수와 결말 일치 |
| test_review.py | 22의 비어 있지 않은 15가지 조합을 모든 클릭 순서와 두 언어로 확인한 128건. 결과표 복습과 재도전 30건 |
| test_backup.py | 18의 정답과 두 경고의 개별 출처, 오답·되돌리기, 19 돌림판, 22의 15개 조합, 24·25에서 경고가 없는지 여섯 화면 크기와 두 언어로 확인 |
| test_spinner.py | 언어별 100개 균등 구간의 중앙값으로 4개 잠금 해제와 96개 실패, 포인터 위치, 중복 클릭 방지와 재추첨 확인. 실제 확률의 표본 추정이 아닌 경계 검사 |
| test_compact.py · test_languages.py | 345×435, 360×470, 400×554, 470×615, 980×710, 1366×768. 작은 창과 큰 화면의 안내·점수·버튼·언어 전환 |
| test_safety.py | 다섯 결말에서 한국어·영어 수칙 페이지 진입과 복귀, 점수·선택 10개·펼침 상태·스크롤 위치 보존, 새 회차 0점, 345×435부터 470×615까지의 버튼과 본문 표시 |

## 파일 확인

[화면 예시](screenshots/)의 장면 16과 [시나리오](OneClick-story.pdf)·[전체 대본](OneClick-scenario.pdf)은 이전 배포본의 기록이다. 현재 장면 16~17의 지시는 [Markdown 대본](script.md)을 따른다. 현재 한영 소형 화면의 버튼 배치는 브라우저 검사로 확인했다.

[회차 연결](screenshots/11-connect.png)·[다시 연결](screenshots/13-reconnect.png)·[제출 미확인](screenshots/14-unconfirmed.png)·[제출 완료](screenshots/12-submitted.png)는 모의 WebView로 확인한 화면이다. 실제 [#12 웹](https://github.com/taehyeon-git/one-click/issues/12)과 배포된 HTTPS 경로, 행사 VM의 실제 조작과 스냅샷 복원은 검증하지 않았다. 외부 앱 입력이나 파일 상태는 채점에 포함하지 않는다.

## 배포 파일 SHA-256

[배포 폴더](../release/)의 파일 식별값이다. 두 실행 파일은 Windows PE x64 GUI 형식이다. `gamestart.exe`는 9,982,976바이트, `RansomwareDemo.exe`는 13,824바이트다. 안내 EXE의 내장 HTML과 배포 HTML의 SHA-256은 모두 `DF224195F63E72555A598E72EB3E9D46A053F84D6582EBE9A9DA70254D49F3FC`다.

| 파일 | SHA-256 |
| --- | --- |
| `release/gamestart.exe` | `D11E189E4B4733A19B005B75EE0140A8ECB11BAE3BF66048ED224F95BC8B5433` |
| `release/RansomwareDemo.exe` | `FDE0986EC9CB4D70DD1C1329D9E0F87DB97F0BDB3977E5F94AD8A493BF13FE6A` |
| `release/gamestart.html` | `DF224195F63E72555A598E72EB3E9D46A053F84D6582EBE9A9DA70254D49F3FC` |
| `release/사용안내.txt` | `85230B18BAEA35A817C529A9E4085B6D75B5E1E52FB006AD1CB58006669BDF54` |
| `release/props/report.txt` | `3625F7479C908C62B65D89D2A3DFF18291E3A4EE8248AE3B23CEF3362542BA84` |
