# Keylog Viewer / HackerMonitor

SQLite DB에 이미 저장된 입력 기록을 브라우저에서 재생하는 운영자 전용 뷰어입니다. 운영자는 호스트 PC의 브라우저에서 VM의 HTTPS 주소로 로그인하며, 참가자에게 제공하는 화면은 아닙니다. 같은 Windows PC·계정에서 실행한 keylogger의 상태·오류 로그도 별도로 확인합니다. 입력을 수집하는 프로그램은 포함하지 않습니다.

외부 폴더명은 `keylogviewer`이며 Python 패키지명은 `ucc_viewer`로 유지합니다. 기존 import, 웹 자산 경로와 빌드 스크립트가 이 구조를 사용합니다.

## 포함한 파일

- `HackerMonitor.exe`: 이번 수정 소스로 재빌드한 Windows 실행 파일.
- `사용방법.txt`: 현재 버전의 실행·진단 사용 안내.
- `ucc_viewer/`: Python 서버, Windows 진입점, 브라우저 화면과 키 동작 재생 소스. `launcher.py`와 `__main__.py`는 소스로 실행할 때 쓰며, 제공 EXE에는 포함되지 않습니다.
- `tools/build_ucc_windows.py`: Windows EXE와 배포 ZIP 생성 스크립트.
- `tests/`: SQLite 읽기·HTTP·백그라운드 실행·런처·키 재생 테스트.

수정 EXE의 빌드 정보와 SHA-256:

```text
빌드 환경: Windows x64 / Python 3.11.9 / PyInstaller 6.22.3 / hooks 2026.11 / cryptography 51.0.1
형식: GUI/windowed (콘솔 창 없음)
SHA-256: 122cc331560679a03d5deb2a9a9d6cb7fc1bc6efd93037c5cf663c9c35c34831
```

EXE의 Python 코드 객체 7개(진입점과 패키지, background, server, diagnostics, auth, tls)를 소스와 재귀적으로 대조해 빌드 경로를 제외한 일치를 확인했습니다. 정적 웹 자산 10개도 원본 바이트와 일치합니다. 개발 환경에 따라 재빌드한 EXE의 파일 해시는 달라질 수 있습니다.

## 제공 EXE 사용

Windows 10/11 64비트의 실험 VM에서 실행합니다. 참가자에게 VM을 제공하기 전에 운영자가 다음 준비를 완료합니다. 자세한 절차는 [사용방법.txt](사용방법.txt)를 참고하세요.

1. VM에서 EXE를 실행할 Windows 계정의 `%LOCALAPPDATA%\HackerMonitor`에 별도로 준비한 **해시 설정 파일 `auth.json`**을 둡니다. 같은 폴더의 `operator-access.json`에 운영자 PC의 IP를 등록합니다. 아래 설정 예시를 따르며, 기존 버전에서 업데이트할 때도 원격 접근 설정이 필요합니다.
2. 기존 DB를 준비하고 `HackerMonitor.exe`를 실행합니다. 인증 설정이나 TLS 파일이 잘못되면 서버를 시작하지 않습니다.
3. 최초 실행으로 생성된 VM의 `certificate-info.txt`를 직접 확인합니다. 호스트 PC 브라우저에서 `https://<VM의 실제 IPv4 주소>:8765`를 열고, 인증서 세부 정보의 SHA-256 지문을 VM 파일의 값과 대조합니다. 접속 주소가 인증서의 SAN에 포함되는지도 확인한 뒤 해당 인증서를 신뢰합니다. 확인되지 않은 인증서 경고를 그대로 통과하거나 비밀번호를 입력하지 않습니다.
4. 검증한 HTTPS 로그인 화면에서 운영자가 정한 고정 비밀번호로 로그인합니다.

- DB 파일: `C:\root\cosmohacks\test.db`
- 테이블과 컬럼: `keylogger.id`, `keylogger.content`
- 기본 수신 주소: `0.0.0.0:8765`
- VM 내부 접속: `https://127.0.0.1:8765`
- 운영자 호스트 PC 접속: `https://<VM의 실제 IPv4 주소>:8765`
- 오류 로그: `%LOCALAPPDATA%\HackerMonitor\server.log`

EXE는 콘솔이나 상태 창, 브라우저를 자동으로 열지 않습니다. 브라우저 탭을 닫아도 서버는 실행 중이며, 종료는 해당 VM의 작업 관리자에서 합니다. 자동 시작 등록은 하지 않습니다.

`0.0.0.0`은 모든 IPv4 인터페이스에서 요청을 받는 설정이며 접속 주소가 아닙니다. 서버는 HTTPS와 운영자 인증을 사용합니다. DB는 읽기 전용으로 열고, DB가 없으면 실제 DB나 데모 DB를 자동 생성하지 않습니다.

## 운영자 인증과 인증서

운영자 비밀번호를 자동 생성하지 않으며 웹 회원가입이나 비밀번호 변경 화면도 없습니다. `%LOCALAPPDATA%\HackerMonitor\auth.json`은 비밀번호 원문이 아닌 해시 설정을 보관합니다. 이 파일과 TLS 개인 키는 저장소·배포 ZIP에 포함하지 않습니다.

`auth.json`이 없는 최초 설정에 한해서 같은 폴더에 운영자가 정한 비밀번호를 담은 `initial-password.txt`를 미리 둘 수 있습니다. UTF-8로 인코딩한 8~256바이트의 비밀번호를 사용하면 첫 실행에서 `auth.json`을 생성합니다. 첫 로그인 성공 시 평문 파일 삭제를 시도하므로, 파일이 남아 있으면 운영자가 확인 후 제거합니다. 별도로 준비한 해시 전용 `auth.json`을 복사하는 경우에는 평문 파일이 필요하지 않습니다. 인증 설정도 초기 설정 파일도 없거나 기존 `auth.json`이 손상되면 시작하지 않습니다.

로그인은 **성공한 시점부터 10분 후 만료**되며 새로고침이나 자동 조회로 연장되지 않습니다. 서버는 기록 화면과 설정·snapshot·events·diagnostics 요청마다 세션을 확인합니다. 만료되면 화면의 기록을 비우고 다시 로그인하도록 전환하며, 로그아웃으로 세션을 끝낼 수도 있습니다. 성공 여부와 관계없이 모든 로그인 시도를 IP별 분당 5회, 전체 분당 30회로 제한합니다.

TLS 파일도 같은 폴더에 최초 한 번 생성합니다. `server-cert.pem`은 공개 인증서, `server-key.pem`은 개인 키, `certificate-info.txt`는 공개 SHA-256 지문과 접속 주소 안내입니다. 인증서는 365일간 유효하며 TLS 1.2 이상을 사용합니다. 기존 파일의 일부 누락·손상·키 불일치·만료는 자동 교체하지 않고 시작 실패로 처리합니다. 제품이 브라우저 인증서 검증을 끄거나 Windows 인증서 저장소를 자동 변경하지 않습니다.

웹 로그인은 같은 Windows 계정으로 로컬 파일을 변경할 수 있는 사람의 권한을 격리하지 않습니다. 운영자는 VM의 실행 계정과 인증 설정·개인 키 파일에 대한 접근도 관리해야 합니다.

### 운영자 PC의 접근 범위와 로그인 제한

`operator-access.json`에는 **접속하는 운영자 PC의 IPv4 주소**를 등록합니다. 아래 예시 주소는 실제 주소로 바꿉니다.

```json
{"version": 1, "allowed_ips": ["192.0.2.10"]}
```

- 파일이 없으면 VM 내부의 `127.0.0.1`만 허용합니다. 원격 운영자는 업데이트 전에 이 파일을 준비해야 합니다. 파일이 잘못되면 서버를 시작하지 않습니다.
- 원격 IPv4는 최대 5개이며, `127.0.0.1`은 자동 허용합니다. 정확한 주소만 지원하며 CIDR·호스트명·중복 주소는 허용하지 않습니다. 변경은 서버 재시작 후 적용됩니다.
- 실제 연결의 출발지 IP로 화면과 API 접근을 확인합니다. 허용되지 않은 요청은 `403`으로 거부하고 로그인 횟수에 포함하거나 비밀번호를 검증하지 않습니다. 프록시 전달 헤더로 주소를 바꿀 수 없습니다.
- 허용된 주소는 성공·실패 모두 IP별 60초간 5회, 전체 30회의 기존 제한을 유지합니다. 최대 6개 주소 × 5회이므로 다른 허용 주소가 한도를 모두 사용해도 자신의 남은 횟수는 사용할 수 있습니다. 같은 NAT·프록시 출발지 IP를 공유하는 운영자는 IP별 한도도 공유합니다. `429`이면 최대 60초 후 재시도합니다.
- 이 설정은 비밀번호 인증을 대체하지 않습니다. Windows 방화벽도 운영자 PC에서 오는 TCP 8765 연결만 허용합니다. 이 도구의 허용목록은 소규모 운영용이며 인터넷 공개 서비스용 접근 제어가 아닙니다.

## DB 내용을 비웠을 때

행을 남긴 채 `content`를 빈 문자열(`''`)로 바꾸면 다음 성공한 DB 조회에서 내용 교체로 감지하고 재생 순서에 맞춰 본문을 비웁니다. 기본 조회 주기는 1초이며, 일시정지 중이거나 대기 중인 재생이 있으면 화면 반영이 늦어질 수 있습니다. 사용자는 기존 EXE에서 이 방식으로 내용을 비운 뒤 본문이 지워지는 동작을 직접 확인했습니다.

`DELETE`로 행 자체를 없앤 경우에는 이미 표시된 행을 자동으로 제거하지 않습니다. 새로고침이나 **처음부터**로 현재 DB를 다시 읽어야 합니다. 본문이 비워져도 최근 기록 미리보기 등은 남을 수 있습니다. 이 동작 확인은 세션 전체 초기화나 기록 파기 검증을 뜻하지 않습니다.

## keylogger 상태·오류 확인

뷰어 서버(`HackerMonitor.exe`)는 **같은 Windows PC의 같은 실행 계정**에서 `%LOCALAPPDATA%\OneClickKeylogger\keylogger.log`와 회전 백업 `keylogger.log.1`을 읽습니다. 파일마다 최대 256 KiB만 읽으며 파일을 변경하지 않습니다. 브라우저를 연 PC와 별개로, 다른 PC·계정에서 실행한 keylogger의 로그는 이 경로로 확인할 수 없습니다.

`/api/diagnostics`를 2초마다 별도로 확인하므로 기록 재생을 일시정지하거나 실행 중 DB 조회에 실패해도 진단 갱신은 계속됩니다. 일반 화면과 촬영 모드의 상단 배너는 가장 최근 오류를 우선 표시하고, 오류가 없으면 가장 최근 경고를 표시합니다. 해당 기록의 시각과 정해진 한국어 안내를 사용하며 로그 원문, 파일 경로와 계정명은 진단 응답이나 배너에 노출하지 않습니다.

- **기록된 오류 없음**은 읽은 로그에서 오류가 발견되지 않았다는 뜻입니다. keylogger 프로세스가 지금 실행 중임을 보장하지 않습니다.
- 로그가 없거나 읽을 수 없으면 **확인 불가**로 표시합니다. 정상 실행으로 간주하지 않습니다.
- 이전 경고·오류는 이후의 keylogger 시작 기록을 읽으면 초기화합니다. 일시적인 DB 오류 뒤 정상 저장으로 회복했다는 별도 기록은 없으므로, 복구만으로 기존 오류 표시가 사라지지는 않습니다.
- 주기적인 실행 신호가 없으므로 작업 관리자 강제 종료나 프로세스 중단을 자동 판별하지 못합니다.

뷰어는 시작할 때 유효한 DB·인증 설정·TLS 파일이 필요합니다. 뷰어 자체가 시작되지 않으면 이 진단 화면도 제공할 수 없으며, 시작 오류는 `%LOCALAPPDATA%\HackerMonitor\server.log`에서 확인합니다. keylogger 로그와 뷰어 로그는 별개입니다. 진단 API도 운영자 로그인 후에만 조회할 수 있습니다.

## 소스로 실행

아래 명령은 저장소 루트에서 시작합니다. Python 3.11 이상과 `cryptography==51.0.1`이 필요합니다. 소스·데모 실행도 위의 인증 설정과 HTTPS를 사용합니다.

```powershell
cd programs/keylogviewer
python -m pip install -r ucc_viewer/requirements.txt
python -m ucc_viewer --demo --host 127.0.0.1 --port 8765
```

브라우저에서 `https://127.0.0.1:8765`를 열고 인증서 확인과 운영자 로그인을 마치면 임시 DB의 가상 문장을 볼 수 있습니다. 터미널에서 `Ctrl+C`로 종료하면 임시 DB도 정리됩니다.

실험용 DB를 지정하려면 같은 폴더에서 실행합니다.

```powershell
python -m ucc_viewer --db "C:\실험용경로\test.db" --host 127.0.0.1 --port 8765
```

설정 파일이 필요하면 `ucc_viewer/config.example.json`을 `ucc_viewer/config.local.json`으로 복사한 뒤 `python -m ucc_viewer --config ucc_viewer/config.local.json`으로 실행합니다. 로컬 설정과 DB는 커밋하지 않습니다. 상세한 화면 조작과 키 재생의 한계는 [소스 안내](ucc_viewer/README.md)를 참고하세요.

## Windows에서 다시 빌드

64비트 Windows Python 환경에서 실행합니다. 아래 명령은 `programs/keylogviewer` 폴더 기준입니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r ucc_viewer/requirements-build.txt
.\.venv\Scripts\python.exe tools/build_ucc_windows.py
```

빌드 결과는 `outputs/ucc_viewer_windows/HackerMonitor.exe`, 배포 ZIP은 `outputs/HackerMonitor-Windows.zip`에 생성됩니다. 이 결과물은 Git에서 제외하며, 위의 제공 EXE를 자동으로 교체하지 않습니다. 빌드는 PyInstaller로 Python·SQLite·웹 자산을 묶고 실제 DB를 포함하지 않습니다. [Windows 안내](ucc_viewer/WINDOWS.md)도 참고하세요.

## 소스 테스트

`programs/keylogviewer`에서 의존성을 설치한 환경으로 실행합니다. Node.js는 개발 테스트에만 필요합니다.

```powershell
python -m unittest discover -s tests -p "test_*.py" -v
node --test tests/test_replay_keys.cjs tests/test_diagnostics.cjs tests/test_auth_ui.cjs
```

Python 테스트 **148개**, Node 테스트 **68개**(키 재생 44개·진단 13개·인증 UI 11개)가 통과했습니다. DB·로그·인증·인증서에는 임시 파일을 사용하고 통신 테스트는 loopback에서 수행합니다.

## 수정 EXE 확인 범위

이번 리뷰 수정으로 재빌드한 EXE는 Windows x64 GUI 형식이며 내장 Python 코드 객체 7개·웹 자산 10개가 현재 소스와 일치합니다. 빌드 검증은 실제 인증서·개인 키·인증 설정·장비별 접근/TLS 설정 파일이 EXE에 들어 있으면 실패합니다.

소스 회귀 테스트는 Python 148개, Node 68개가 통과했습니다. 다른 허용 IP가 로그인 횟수를 사용한 상황, 비허용 IP 차단, 기존 인증·만료·DB·진단 동작과 TLS 주소 변경을 포함합니다. 인증서 검증을 켠 실제 loopback TLS 연결로 명시 IP의 일치·불일치도 확인했습니다.

새 EXE를 임시 LOCALAPPDATA·합성 DB에서 직접 실행해 21개 항목을 확인했습니다. 인증 전 차단, 로그인·로그아웃, 허용 IP별 한도 독립성, 비허용 IP의 위조 전달 헤더·유효 쿠키 요청 차단, 설정 IP 변경 시 종료 코드 1과 기존 파일 보존, 인증서 재생성 후 새 IP 검증·이전 IP 거부, DB 파일 해시 불변과 테스트 프로세스 정리를 포함합니다. 실제 VM 네트워크나 사용자 인증 설정·신뢰 저장소는 사용하지 않았습니다.

이전 커밋 `5b4707d`에는 사용자가 보고한 VM HTTPS 접속·지문 확인·로그인 화면 자료가 있습니다. **이번 재빌드 EXE의 VM·호스트 PC 간 수동 확인은 아직 수행하지 않았습니다.** 이전 VM 검증 결과를 이번 빌드의 검증으로 확대하지 않습니다.

## 리뷰용 화면 자료

인증 전 화면은 사용자가 제공한 실제 VM 접속 화면입니다. 입력란은 비어 있고, 비밀번호·접속 주소·계정명·기록 내용은 포함하지 않습니다.

![인증 전 운영자 로그인 화면](docs/operator-login.png)

인증 후 화면은 별도의 임시 DB·로그와 가상 계정·문구만 사용한 로컬 재현 화면입니다. 실제 참가자의 입력이나 운영자의 인증 설정은 사용하지 않았습니다.

![인증 후 가상 데이터 예시](docs/authenticated-example.png)
