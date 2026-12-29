# ONECLICK 체험 진행 도구

`gamestart.exe`는 **교육용 Windows VM 안에서 사용하는 이야기·퀴즈 진행 도구**입니다. 참가자는 논문 제출을 앞둔 연구자가 되어 파일 잠금과 입력 유출 상황을 차례로 경험하고, 대응 방법을 선택합니다.

**6개 장 · 전체 34장면 · 퀴즈 10개/100점 · 결말 5개 · 한국어/영어**로 구성됩니다. 한 회차는 분기에 따라 27개 또는 29개 장면이며, 예상 체험 시간은 약 8~12분입니다.

## 실행 파일과 설명 자료

| 파일 | 용도 |
| --- | --- |
| [gamestart.exe](release/gamestart.exe) | Windows VM에서 실행하는 안내 창 |
| [gamestart.html](release/gamestart.html) | 브라우저에서 여는 같은 안내 화면 |
| [preview.html](release/preview.html) | 모의 바탕화면·메모장·브라우저가 포함된 리허설 |
| [사용안내](release/사용안내.txt) | 준비물, 실행 방법, 회차 운영 |
| [기능 명세서](docs/specification.md) | 장면 흐름, 상태·채점·엔딩·데이터 구조 |
| [시나리오 PDF](docs/OneClick-story.pdf) / [Markdown](docs/story.md) | 이야기와 장별 체험 의도 |
| [전체 대본 PDF](docs/OneClick-scenario.pdf) / [Markdown](docs/script.md) | 장면별 대사·선택지·피드백 |
| [검증 기록](docs/verification.md) | 빌드와 자동 검증 결과 |

GitHub에서는 EXE 또는 HTML 파일을 연 뒤 **Download raw file**로 내려받습니다. 브라우저 주소 입력 없이 EXE를 실행할 수 있습니다.

## 실행 조건과 준비

- 64비트 Windows, .NET Framework 4.6.2 이상, Microsoft Edge WebView2 Runtime이 필요합니다.
- 기본 안내 화면은 서버 없이 실행됩니다. 출처 원문 열기와 웹 검색에는 인터넷이 필요합니다.
- EXE는 서명되지 않은 실행 파일입니다. WebView2를 사용할 수 없으면 실행 오류 안내에 따라 `gamestart.html`을 브라우저에서 엽니다.

교육용 VM 바탕화면에 아래 네 파일을 놓고 시작 상태를 스냅샷으로 준비합니다.

```text
gamestart.exe
report.txt       ← release/props/report.txt
ransomware.html  ← release/props/ransomware.html
keylogger.ico    ← release/props/keylogger.ico
```

소품의 파일 잠금 화면과 키로거 아이콘은 모의 연출입니다. 실제 개인 문서·계정 정보 대신 제공된 논문 소품과 가상 문자열을 사용합니다. 참가자 안내와 회차 사이 정리는 [사용안내](release/사용안내.txt)를 따릅니다.

## 참가자 흐름과 조작

```mermaid
flowchart LR
    A[GAME START / 플레이 방법] --> B[논문 확인과 파일 잠금 상황]
    B --> C[대응 선택과 백업 복원 이야기]
    C --> D[입력 유출과 계정 보호 이야기]
    D --> E[제출 또는 연장 선택]
    E --> F[결말 / 선택별 결과표]
```

- 파일·메모장·브라우저 활동은 참가자가 직접 수행하고 `다음 단계`를 누릅니다. 안내 도구가 실제 VM 활동의 완료 여부를 자동 판정하지 않습니다.
- 퀴즈는 각 0점 또는 10점이며, 선택 직후 상단 점수와 진행 표시가 바뀝니다. 결과표에서 선택 내역과 대응 설명을 다시 볼 수 있습니다.
- 결말은 총점 등급이 아니라 제출 여부와 특정 대응 선택의 조합으로 결정됩니다.
- `이전`, `기록`, 결과표의 다시 시작 기능은 돌아간 장면부터 이후 선택·점수를 지웁니다. 언어 전환은 현재 진행을 유지합니다.
- 진행 기록은 실행 중 메모리에 있습니다. 창을 닫거나 HTML을 새로고침하면 새 회차가 시작됩니다.
- EXE 안내 창은 오른쪽 위에 고정되며 최소화할 수 있습니다. 다른 앱에 가려지면 작업 표시줄의 편지 아이콘으로 돌아옵니다.

### 화면 예시

아래는 배포 HTML을 Chrome에서 표시한 화면입니다. EXE는 같은 HTML을 WebView2로 표시합니다.

| 시작 화면 | 선택·퀴즈 | 결과표 |
| --- | --- | --- |
| ![시작 화면](docs/screenshots/01-start.png) | ![선택과 퀴즈](docs/screenshots/02-quiz.png) | ![결과표](docs/screenshots/03-results.png) |

## 소스와 빌드

```text
scenarios/oneclick/
├── src/                 # C# 실행기, HTML/JS, 이야기·번역, 이미지, 테스트
├── release/             # EXE, 자체 포함 HTML, 사용안내와 props 소품
├── docs/                # 기능 명세, 시나리오·대본, PDF, 검증과 화면 자료
├── requirements-dev.txt # 브라우저 검증 의존성의 고정 버전
└── build/               # 빌드 중 생성; Git에서 제외
```

아래 명령은 `scenarios/oneclick` 폴더에서 실행합니다. HTML 생성에는 Python 표준 라이브러리만 사용하며 Python 3.11에서 검증했습니다.

```powershell
python -B -X utf8 src/build.py
python -B -X utf8 src/preview.py
powershell.exe -NoProfile -ExecutionPolicy Bypass -File src/launcher.ps1
```

`launcher.ps1`은 Windows의 .NET Framework C# 컴파일러를 사용합니다. Microsoft WebView2 SDK `1.0.3537.50`을 공식 NuGet 주소에서 받아 SHA-256을 확인하고, HTML·아이콘·라이브러리를 포함한 EXE를 만듭니다. 마지막에 `--check`로 **화면을 띄우지 않는 WebView2 자체 검사**를 실행합니다. SDK와 검사 프로필·로그는 `build/`에 보관합니다. 최초 SDK 다운로드에는 인터넷이 필요합니다.

시나리오의 원본은 `src/story.json`, 영문 번역은 `src/en*.json`과 `src/localize.py`, 표시·진행 처리는 `src/engine.js`입니다. PDF는 함께 제공하는 문서 산출물이며 위 명령은 HTML·EXE를 생성합니다.

## 자동 검증 실행

Python과 Google Chrome을 설치한 뒤 별도의 가상 환경에서 실행합니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
foreach ($name in @('test_story','test_compact','test_languages','test_library','test_search_links','test_preview','test_exercise')) {
    & .\.venv\Scripts\python.exe -B -X utf8 "src/$name.py"
    if ($LASTEXITCODE -ne 0) { throw "$name failed" }
}
```

테스트는 별도 headless Chrome 컨텍스트에서 로컬 HTML과 합성 입력을 사용합니다. 실제 VM 복원이나 참가자의 개인 데이터를 대상으로 하지 않습니다. 네트워크 요청은 차단하거나 테스트 응답으로 대체하고, 리허설 화면 자료는 `build/`에 생성합니다.

이미지·소품·라이브러리의 출처는 [출처 및 배포 자료](docs/assets.md)를 참고하세요.
