# ONECLICK 체험 진행 안내 도구

`gamestart.exe`는 **교육용 Windows VM 화면 한쪽에 띄워 두는 독립적인 체험 진행 안내 도구**입니다. 다음 활동을 안내하고, 이야기·대응 선택·채점·분기 결말을 보여 줍니다. 참가자는 안내를 보며 운영자가 별도로 준비한 체험 프로그램과 메모장·브라우저를 사용한 뒤 안내 창으로 돌아옵니다.

407호 윤재하가 지운 문장이 단체방에 올라왔습니다. 옆방 한서윤은 재하의 이름으로 온 교정본을 열었고, 두 사람이 함께 쓴 논문은 읽을 수 없게 됐습니다. 참가자는 두 연구자의 시점에서 계정을 보호하고 복원할 원고를 고릅니다. 다섯 결말은 모두 결과표와 예방·대응 수칙으로 이어집니다.

**6개 장 · 전체 34장면 · 퀴즈 10개/100점 · 결말 5개 · 한국어/영어**로 구성됩니다. 한 회차는 분기에 따라 27개 또는 29개 장면이며, 예상 체험 시간은 약 8~12분입니다.

## 실행 파일과 설명 자료

| 파일 | 용도 |
| --- | --- |
| [gamestart.exe](release/gamestart.exe) | Windows VM에서 실행하는 안내 창 |
| [RansomwareDemo.exe](release/RansomwareDemo.exe) | 장면 16~17에서 여는 별도 가상 파일 잠금 체험 창 |
| [gamestart.html](release/gamestart.html) | 브라우저용 오프라인 안내와 로컬 채점 |
| [report.txt](release/props/report.txt) | 윤재하와 한서윤의 가상 논문 원고 |
| [사용안내](release/사용안내.txt) | 준비물, 실행 방법, 회차 운영 |
| [기능 명세서](docs/specification.md) | 장면 흐름, 상태·채점·엔딩·데이터 구조 |
| [시나리오 PDF](docs/OneClick-story.pdf) / [Markdown](docs/story.md) | 이야기와 장별 체험 의도 |
| [전체 대본 PDF](docs/OneClick-scenario.pdf) / [Markdown](docs/script.md) | 장면별 대사·선택지·피드백 |
| [검증 기록](docs/verification.md) | 빌드와 자동 검증 결과 |

GitHub에서는 EXE 또는 HTML 파일을 연 뒤 **Download raw file**로 내려받습니다. 브라우저 주소 입력 없이 EXE를 실행할 수 있습니다.

## 실행 조건과 준비

- 64비트 Windows, .NET Framework 4.6.2 이상, Microsoft Edge WebView2 Runtime이 필요합니다.
- 기본 안내 화면은 서버 없이 실행됩니다. 출처 원문 열기와 웹 검색에는 인터넷이 필요합니다. 장면 05에서는 인터넷이 없을 때 검색을 건너뛰고 다음 단계로 진행할 수 있습니다.
- EXE는 서명되지 않은 실행 파일입니다. WebView2를 사용할 수 없으면 실행 오류 안내에 따라 `gamestart.html`을 브라우저에서 엽니다.

교육용 VM을 쓰는 행사에서는 아래 세 파일을 **같은 바탕화면 폴더**에 놓고 시작 상태를 준비합니다. 입력 유출 활동의 준비물은 운영자가 별도로 마련합니다. 이 저장소 작업에서는 VM에 파일을 설치하지 않습니다.

```text
gamestart.exe
RansomwareDemo.exe  ← release/RansomwareDemo.exe
report.txt       ← release/props/report.txt
```

01에서 실제 `report.txt` 원고를 읽습니다. 16에서 별도의 `RansomwareDemo.exe`를 열고 가상 잠금을 시작한 뒤 17에서 잠긴 **가상 사본**의 미리보기를 확인합니다. 이 EXE는 제공된 `report.txt`를 읽기 전용으로 확인하고 세 문서의 바이트를 메모리에서만 XOR 255로 바꿉니다. 검은 화면은 체험 창의 배경이며 실제 파일이나 Windows 배경은 바꾸지 않습니다. 창을 닫거나 다시 열면 가상 상태가 초기화됩니다. 안내 도구는 체험 창을 자동 실행하거나 상태를 감지하지 않습니다. 참가자 안내와 회차 사이 정리는 [사용안내](release/사용안내.txt)를 따릅니다.

## 웹 회차 연결과 답안 제출 (EXE 전용)

[#9의 제출 규격](https://github.com/taehyeon-git/one-click/issues/9)에 맞춘 EXE 기능입니다. 실제 운영에는 [#12 웹 화면](https://github.com/taehyeon-git/one-click/issues/12)과 [#13 API 및 Pages 경로](https://github.com/taehyeon-git/one-click/issues/13)가 필요합니다. 연결을 건너뛰어도 끝까지 플레이할 수 있습니다.

1. 웹에서 현재 회차의 연결 코드를 발급받습니다. EXE의 플레이 방법 또는 결과표에서 **회차 연결**을 누르고 12자 코드를 입력합니다. 코드는 최대 2분간 유효합니다.
2. 결과표에서 답안을 검토하고 **최종 제출**을 누릅니다. 퀴즈 10개의 선택과 28번의 결정을 한 번에 보냅니다. 이야기 속 논문 제출 버튼은 답안을 전송하지 않습니다.
3. 결과표 상단의 **임시 결과**는 EXE에서 계산한 점수와 결말입니다. 서버 응답을 확인하면 **서버 확정 결과**로 바뀝니다. 응답을 받지 못했다면 **다시 시도**로 같은 요청만 재전송합니다. 창을 닫았거나 **웹에서 확인 필요**가 표시되면 웹에서 제출 여부를 확인합니다. 체험 종료도 웹에서 진행합니다.

**웹에서 코드를 재발급했다면** 기존 연결은 만료됩니다. 최종 제출 전에 플레이 방법 또는 결과표에서 **다시 연결**을 누르고 같은 회차의 새 코드를 입력하세요. 기존 선택과 점수는 유지됩니다.

최초 제출이 연결 만료로 거절되면 웹에서 회차 상태를 먼저 확인하세요. 아직 진행 중인 경우에만 **회차 연결**에서 새 코드를 입력하고 **최종 제출**을 누르세요. 저장 여부가 불확실하면 같은 요청을 재시도하거나 웹에서 결과를 확인하세요.

### 운영자 설정

VM 이미지 준비 시 관리자 PowerShell에서 `ONECLICK_PUBLIC_ORIGIN`을 **참가자 웹과 같은 공개 HTTPS 주소**로 설정합니다. 아래 예시 주소를 실제 운영 주소로 바꾸세요. 경로, 쿼리, 로그인 정보, 비밀값을 넣지 않습니다.

```powershell
[Environment]::SetEnvironmentVariable('ONECLICK_PUBLIC_ORIGIN', 'https://play.example.com', [EnvironmentVariableTarget]::Machine)
```

EXE는 실행할 때 시스템 설정을 한 번 읽습니다. 주소를 변경하면 재실행하세요. 미설정 시 회차 연결을 누르면 설정 안내가 표시되며 기본 플레이와 로컬 채점은 유지됩니다. 독립 HTML에는 회차 연결과 전송 기능이 표시되지 않습니다.

| 회차 연결 | 제출 전 다시 연결 |
| --- | --- |
| ![회차 연결](docs/screenshots/11-connect.png) | ![다시 연결과 최종 제출](docs/screenshots/13-reconnect.png) |

| 임시 결과 · 제출 미확인 | 서버 확정 결과 |
| --- | --- |
| ![응답 유실 후 재시도](docs/screenshots/14-unconfirmed.png) | ![서버 점수와 결말](docs/screenshots/12-submitted.png) |

위 화면은 WebView 메시지를 모의한 테스트에서 캡처했습니다.

## 참가자 흐름과 조작

```mermaid
flowchart TD
    A["GAME START와 플레이 방법"] --> B["01–06 논문 확인과 키로거 모의 체험"]
    B --> C["07–15 입력 유출 발견과 계정 보호"]
    C --> D["16–18 랜섬웨어 모의 체험과 대응 판단"]
    D -->|지불| E["19 돌림판과 20 또는 21의 결과"]
    D -->|그 외| F["22–27 연결 분리와 원고 복구"]
    E --> F
    F --> G["28 제출 또는 연장 요청"]
    G --> H["29–33 결말 한 가지"]
    H --> I["34 후일담과 결과표"]
    I --> J["예방·대응 수칙"]
```

- 파일·메모장·브라우저 활동은 참가자가 직접 수행하고 `다음 단계`를 누릅니다. 안내 도구가 실제 VM 활동의 완료 여부를 자동 판정하지 않습니다.
- 퀴즈는 각 0점 또는 10점이며, 선택 직후 상단 점수와 진행 표시가 바뀝니다. 결과표에서 선택 내역과 대응 설명을 다시 볼 수 있습니다.
- 결말은 제출 여부와 특정 대응 선택의 조합으로 결정됩니다.
- 결과표의 `예방·대응 수칙 보기`에서 키로거와 랜섬웨어의 예방법, 의심될 때의 행동과 국내 상담 번호를 확인합니다. `← 결과표`는 점수와 선택 내역을 유지합니다. `처음 화면으로`는 회차를 초기화합니다.
- `이전`, `기록`, 결과표의 다시 시작 기능은 돌아간 장면부터 이후 선택·점수를 지웁니다. 언어 전환은 현재 진행을 유지합니다.
- 전송 중이거나 저장 여부를 알 수 없는 경우, 제출이 확정된 경우에는 처음으로 돌아가거나 선택을 바꿀 수 없습니다. 제출 전의 초기화는 로컬 진행만 지우고 웹 회차 연결은 유지합니다.
- 창을 닫으면 로컬 기록과 연결 정보가 사라집니다. 웹에서 회차가 아직 진행 중이고 미제출 상태라면 새 코드를 발급받아 다시 연결하세요. EXE 재실행이나 HTML 새로고침으로 웹에 제출한 결과가 지워지지는 않습니다.
- EXE 안내 창은 제목 표시줄과 테두리 없이 오른쪽 위에 고정됩니다. 안내 창을 선택하고 `Alt+F4`를 누르면 종료됩니다. 다른 앱에 가려지면 작업 표시줄의 편지 아이콘으로 돌아옵니다.

### 화면 예시

아래는 배포 HTML을 Chrome에서 표시한 화면입니다. EXE는 같은 HTML을 WebView2로 표시합니다.

| 시작 화면 | 선택·퀴즈 | 결과표 |
| --- | --- | --- |
| ![시작 화면](docs/screenshots/01-start.png) | ![선택과 퀴즈](docs/screenshots/02-quiz.png) | ![결과표](docs/screenshots/03-results.png) |

| 18 · 백업을 찾았을 때 | 19 · 가상의 지불 결과 | 22 · 선택별 해설 |
| --- | --- | --- |
| ![백업 정답과 두 가지 주의 문구](docs/screenshots/08-backup.png) | ![조사 비율과 가상 결과를 구별한 돌림판](docs/screenshots/09-wheel.png) | ![네 가지 연결의 분리 판정](docs/screenshots/10-isolation.png) |

| 예방·대응 수칙 | Prevention & response |
| --- | --- |
| ![한국어 복습 화면](docs/screenshots/06-safety-ko.png) | ![영어 복습 화면](docs/screenshots/07-safety-en.png) |

작은 창에서의 [한국어](docs/screenshots/04-compact-ko.png)와 [영어](docs/screenshots/05-compact-en.png) 활동 안내도 확인할 수 있습니다. 16에서 최소화하는 창은 별도의 모의 체험 창입니다.

## 소스와 빌드

```text
scenarios/oneclick/
├── src/                 # C# 실행기, HTML/JS, 이야기·번역, 이미지, 테스트
├── release/             # EXE, 자체 포함 HTML, 사용안내와 props/report.txt
├── docs/                # 기능 명세, 시나리오·대본, PDF, 검증과 화면 자료
├── requirements-dev.txt # 브라우저 검증 의존성의 고정 버전
└── build/               # 빌드 중 생성; Git에서 제외
```

아래 명령은 `scenarios/oneclick` 폴더에서 실행합니다. HTML 생성에는 Python 표준 라이브러리만 사용하며 Python 3.11에서 검증했습니다.

```powershell
python -B -X utf8 src/build.py
powershell.exe -NoProfile -ExecutionPolicy Bypass -File src/launcher.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File src/build-ransomware-demo.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File src/package-desktop-demo.ps1
```

`launcher.ps1`은 Windows의 .NET Framework C# 컴파일러를 사용합니다. Microsoft WebView2 SDK `1.0.3537.50`을 공식 NuGet 주소에서 받아 SHA-256을 확인하고, HTML·아이콘·라이브러리를 포함한 EXE를 만듭니다. 마지막에 `--check`로 **화면을 띄우지 않는 WebView2 자체 검사**를 실행합니다. SDK와 검사 프로필·로그는 `build/`에 보관합니다. 최초 SDK 다운로드에는 인터넷이 필요합니다.

배포 HTML은 Windows 실행 파일에 내장한 리소스와 바이트 단위로 일치하도록 CRLF로 저장합니다. Git의 줄바꿈 변환은 이 생성 파일에 적용하지 않습니다.

시나리오의 원본은 `src/story.json`, 영문 번역은 `src/en*.json`과 `src/localize.py`, 표시·진행 처리는 `src/engine.js`입니다. PDF는 함께 제공하는 문서 산출물이며 위 명령은 HTML·EXE를 생성합니다.

## 자동 검증 실행

Python과 Google Chrome을 설치한 뒤 별도의 가상 환경에서 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
foreach ($name in @('test_story','test_compact','test_languages','test_spinner','test_backup','test_review','test_safety','test_submission')) {
    & .\.venv\Scripts\python.exe -B -X utf8 "src/$name.py"
    if ($LASTEXITCODE -ne 0) { throw "$name failed" }
}
powershell.exe -NoProfile -ExecutionPolicy Bypass -File src/test_answer_client.ps1
```

브라우저 검사는 headless Chrome에서 로컬 HTML과 미리 정한 선택을 사용합니다. Windows용 C# 검사는 메모리 안에서 HTTP 응답을 모의하며 운영 주소나 실제 연결 코드가 필요 없습니다. 검증 범위와 실행 결과는 [검증 기록](docs/verification.md)을 참고하세요.

이미지·소품·라이브러리의 출처는 [출처 및 배포 자료](docs/assets.md)를 참고하세요.
