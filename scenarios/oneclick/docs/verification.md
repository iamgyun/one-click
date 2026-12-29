# 빌드·검증 기록

검증일: **2026-12-29 UTC**. Windows x64에서 이 PR의 `scenarios/oneclick` 폴더를 기준으로 실행했다.

## 환경과 빌드

- Python 3.11, Playwright 1.66.0, greenlet 3.5.6
- Google Chrome 159.0.8154.113, headless 및 별도 테스트 컨텍스트
- Windows PowerShell 5.1, Windows .NET Framework C# 컴파일러
- Microsoft WebView2 SDK 1.0.3537.50 및 로컬 WebView2 Runtime

| 실행 명령 | 결과 |
| --- | --- |
| `python -B -X utf8 src/build.py` | 이야기 검증 및 자체 포함 HTML 생성 성공, 34장면 |
| `python -B -X utf8 src/preview.py` | 모의 바탕화면 리허설 HTML 생성 성공 |
| `powershell.exe -NoProfile -ExecutionPolicy Bypass -File src/launcher.ps1` | x64 Windows GUI EXE 빌드 및 숨김 WebView2 자체 검사 통과 |

EXE 자체 검사는 제목 화면 → 플레이 방법 → 첫 장면, 초기 점수 `0/100`·문제 수 `0/10`, 한국어 → 영어 → 한국어 전환, 출처 11개, 아이콘, 오른쪽 위 고정 위치와 최소화 가능 상태를 확인했다. EXE에 내장된 HTML과 `release/gamestart.html`이 바이트 단위로 일치함도 확인했다.

## 브라우저 검증

아래 일곱 스크립트를 `python -B -X utf8 src/<파일명>`으로 실행했고 모두 종료 코드 0으로 통과했다.

| 스크립트 | 확인한 동작 |
| --- | --- |
| `test_story.py` | 34장면, 결말 5개와 분기 우선순위, 10문제 실시간 채점, 0점·100점, 재추첨과 다시 진행 |
| `test_compact.py` | 400×554·360×470·470×615에서 34장면, 실제 버튼 접근, 안내·기록·결과, 점수 되돌리기 |
| `test_languages.py` | 345~1366px 폭에서 한국어·영어 안내·장면·피드백·기록·점수·결과·돌림판 |
| `test_library.py` | 4개 화면 크기의 모의 검색 시작 화면, 두 언어, 검색 사이트 링크 표시와 오프라인 상태 |
| `test_search_links.py` | 검색 문자열 없는 세 홈페이지 링크, 직접 클릭으로만 열기, 모의 응답, 기존 안내 장면 유지 |
| `test_preview.py` | 4개 크기의 모의 바탕화면, 안내 위치·최소화, 가상 메모장, 합성 메모 다운로드, 복귀·기록 |
| `test_exercise.py` | 3개 크기의 정상 시작부터 메모·브라우저·대본 기반 공개 장면·초기화까지 진행 |

외부 요청은 차단하거나 테스트 응답으로 대체했다. 기존 사용자 브라우저 프로필은 사용하지 않았다. 테스트 입력과 화면 캡처는 가상의 문장과 이야기 데이터다.

## 문서와 배포물

- 시나리오 PDF 8쪽과 전체 대본 PDF 16쪽에 현재 34장면 구성이 반영되어 있다. 표지·본문·마지막 페이지를 렌더링해 글자와 배치를 확인했다.
- 시작·퀴즈·결과 화면을 배포 HTML에서 캡처했다. [화면 자료](screenshots/)는 실제 VM 연결 화면이 아닌 로컬 브라우저 렌더링이다.
- 문서의 로컬 상대 링크와 배포 파일 목록, 커밋 대상의 공백·민감 설정 포함 여부를 확인했다.
- 실제 VMware/noVNC 환경에서의 참가자 조작과 스냅샷 복원은 이 로컬 빌드·브라우저 검증에서 실행하지 않았다.

## 실행 파일 식별

- 파일: `release/gamestart.exe`
- 크기: 9,921,536 bytes
- 형식: Windows PE x64, GUI subsystem
- SHA-256: `f8d34829901e92b1e0450ffffef290e426b2bcd36e799fd8f13fdbb8ea5a8513`

빌드 산출물의 식별값이며 소스 변경 후 다시 빌드하면 갱신해야 한다.
