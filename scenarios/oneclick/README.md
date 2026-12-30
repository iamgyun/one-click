# ONECLICK 체험 진행 안내 도구

`gamestart.exe`는 **교육용 Windows VM 화면 한쪽에 띄워 두는 독립적인 체험 진행 안내 도구**입니다. 다음 활동을 안내하고, 이야기·대응 선택·채점·분기 결말을 보여 줍니다. 참가자는 안내를 보며 운영자가 별도로 준비한 체험 프로그램과 메모장·브라우저를 사용한 뒤 안내 창으로 돌아옵니다.

407호 윤재하가 지운 문장이 단체방에 올라왔습니다. 옆방 한서윤은 재하의 이름으로 온 교정본을 열었고, 두 사람이 함께 쓴 논문은 읽을 수 없게 됐습니다. 참가자는 두 연구자의 시점에서 계정을 보호하고 복원할 원고를 고릅니다. 다섯 결말은 모두 결과표와 예방·대응 수칙으로 이어집니다.

**6개 장 · 전체 34장면 · 퀴즈 10개/100점 · 결말 5개 · 한국어/영어**로 구성됩니다. 한 회차는 분기에 따라 27개 또는 29개 장면이며, 예상 체험 시간은 약 8~12분입니다.

## 실행 파일과 설명 자료

| 파일 | 용도 |
| --- | --- |
| [gamestart.exe](release/gamestart.exe) | Windows VM에서 실행하는 안내 창 |
| [gamestart.html](release/gamestart.html) | 브라우저에서 여는 같은 안내 화면 |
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

교육용 VM 바탕화면에 아래 안내 도구와 논문 소품을 놓고 시작 상태를 스냅샷으로 준비합니다. 장면에서 사용하는 입력 유출·파일 잠금 체험 파일은 운영자가 별도로 준비합니다.

```text
gamestart.exe
report.txt       ← release/props/report.txt
```

이 폴더에 포함된 체험 소품은 `report.txt` 한 개입니다. 첫 장면에서 원고를 확인하고 17에서 같은 파일을 다시 엽니다. 27에서 두 사람이 확인하는 표 7의 04:17~04:18은 ‘측정값 없음’으로 표시됩니다. 실제 개인 문서·계정 정보 대신 제공된 논문 소품과 가상 문자열을 사용합니다. 안내 도구는 별도 체험 파일을 실행하거나 완료 상태를 감시하지 않습니다. 참가자 안내와 회차 사이 정리는 [사용안내](release/사용안내.txt)를 따릅니다.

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
- 진행 기록은 실행 중 메모리에 있습니다. 창을 닫거나 HTML을 새로고침하면 새 회차가 시작됩니다.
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
```

`launcher.ps1`은 Windows의 .NET Framework C# 컴파일러를 사용합니다. Microsoft WebView2 SDK `1.0.3537.50`을 공식 NuGet 주소에서 받아 SHA-256을 확인하고, HTML·아이콘·라이브러리를 포함한 EXE를 만듭니다. 마지막에 `--check`로 **화면을 띄우지 않는 WebView2 자체 검사**를 실행합니다. SDK와 검사 프로필·로그는 `build/`에 보관합니다. 최초 SDK 다운로드에는 인터넷이 필요합니다.

배포 HTML은 Windows 실행 파일에 내장한 리소스와 바이트 단위로 일치하도록 CRLF로 저장합니다. Git의 줄바꿈 변환은 이 생성 파일에 적용하지 않습니다.

시나리오의 원본은 `src/story.json`, 영문 번역은 `src/en*.json`과 `src/localize.py`, 표시·진행 처리는 `src/engine.js`입니다. PDF는 함께 제공하는 문서 산출물이며 위 명령은 HTML·EXE를 생성합니다.

## 자동 검증 실행

Python과 Google Chrome을 설치한 뒤 별도의 가상 환경에서 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
foreach ($name in @('test_story','test_compact','test_languages','test_spinner','test_backup','test_review','test_safety')) {
    & .\.venv\Scripts\python.exe -B -X utf8 "src/$name.py"
    if ($LASTEXITCODE -ne 0) { throw "$name failed" }
}
```

테스트는 별도 headless Chrome 컨텍스트에서 로컬 HTML과 미리 정한 선택을 사용합니다. 실제 VM 복원이나 참가자의 개인 데이터를 대상으로 하지 않습니다. 검증 범위와 실행 결과는 [검증 기록](docs/verification.md)을 참고하세요.

이미지·소품·라이브러리의 출처는 [출처 및 배포 자료](docs/assets.md)를 참고하세요.
