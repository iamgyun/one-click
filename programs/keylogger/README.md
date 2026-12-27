# Windows Keylogger

PR #21 리뷰에서 지적된 저장 실패와 메모리 대기열 처리를 수정한 Python 소스와 Windows 실행 파일을 보관합니다. 실행 파일도 이번 수정 소스로 다시 빌드해 함께 갱신합니다.

이 프로그램은 실행 중인 Windows 환경의 **전역 키보드 입력**을 기록합니다. 체험 앱의 특정 입력창만 대상으로 하지 않습니다. 프로젝트의 실습용 Windows PC/VM에서 예시 입력으로 사용합니다.

## 파일

| 파일 | 용도 |
| --- | --- |
| `keylogger.exe` | 수정 소스와 함께 갱신하는 Windows 실행 파일 |
| `keylogger.py` | 저장 실패 중단·대기열 상한·종료 코드를 포함한 소스 |
| `requirements-build.txt` | 이번 Windows 빌드에 사용한 의존성 버전 |
| `tests/test_keylogger.py` | 가짜 입력·모의 리스너·임시 DB를 사용하는 회귀 테스트 |
| `tools/verify_build.py` | EXE를 실행하지 않고 소스 대응 및 내장 코드 회귀 테스트 확인 |

수정 EXE의 빌드 정보와 SHA-256:

```text
빌드 환경: Windows x64 / Python 3.14.11 / pynput 1.8.2 / PyInstaller 6.22.3
빌드 형식: Windows x64 windowed (콘솔 창 없음)
SHA-256: c4bdbb4ad3a8226985e5d0c844c09bd124cf3336675a643a023d9301f5365630
```

PowerShell에서 `Get-FileHash .\keylogger.exe -Algorithm SHA256`으로 확인할 수 있습니다. 이 값은 파일의 동일성을 확인하기 위한 것입니다.

재빌드본과 수정 소스의 대응 확인 결과는 아래 확인 범위에 기록합니다.

## 실행과 종료

1. 실습용 Windows PC/VM으로 `keylogger.exe`를 복사해 실행합니다.
2. 별도 창, 콘솔, 트레이 아이콘이나 브라우저가 열리지 않습니다. 실행 여부는 작업 관리자에서 `keylogger.exe` 프로세스로 확인합니다.
3. 예시 문자열을 입력하면 약 1초마다 해당 사용자의 `content` 뒤에 추가됩니다.
4. 종료할 때는 작업 관리자에서 해당 `keylogger.exe`의 **프로세스 트리를 종료**합니다.

Python을 따로 설치할 필요는 없습니다. Windows 시작 프로그램이나 자동 재실행을 등록하지 않습니다. 실행 계정에는 DB와 아래 로그 경로의 생성·쓰기 권한이 필요합니다.

작업 관리자에서 강제 종료하면 마지막 저장과 프로그램의 정상 종료 코드를 보장할 수 없으며, 아직 저장되지 않은 입력이 유실될 수 있습니다.

## 상태와 오류 로그

- 위치: `%LOCALAPPDATA%\OneClickKeylogger\keylogger.log`
- 보관: 파일당 256 KiB, 백업 1개(`keylogger.log.1`)
- 내용: 실행 상태와 오류 정보. 입력 원문은 로그에 기록하지 않습니다.

백그라운드 진입점 `run_background(log_path=None)`이 로그를 준비합니다. 실행·저장 오류는 콘솔 출력 대신 이 로그에서 확인합니다.

## 저장 실패와 종료 상태

- 큐, 저장 대기 목록과 DB 저장 중인 입력을 합쳐 최대 **4,096개 이벤트·65,536자**까지 보관합니다. 어느 상한이든 초과하는 새 입력이 들어오면 수집을 즉시 중단하고 실패로 종료합니다.
- DB 저장에 **3회 연속 실패**하면 수집을 중단합니다. 종료 정리에서 남은 입력의 최종 저장을 최대 한 번 더 시도합니다.
- 최종 저장 실패는 종료 코드 `1`로 반환합니다. 대기열 초과 또는 연속 저장 실패로 중단한 경우에는 마지막 저장이 성공해도 실패 상태와 종료 코드 `1`을 유지합니다.
- 정상 종료 코드는 `0`입니다. 실행 오류 뒤에 Enter 입력을 기다리지 않고 종료하므로 호출한 프로그램이 종료 코드를 확인할 수 있습니다.

메모리 상한은 DB에 누적된 전체 기록의 보관량 제한이 아닙니다.

## 저장 데이터

- DB: `C:\root\cosmohacks\test.db`
- 테이블: `keylogger`
- `id`: 실행한 Windows 사용자명
- `content`: 누적 입력 문자열

저장하는 것은 키 이벤트를 이어 붙인 기록입니다. 예를 들어 Backspace는 기존 문자를 지우지 않고 `[BACKSPACE]`로 남으므로, 입력창에 최종 표시된 텍스트와는 다를 수 있습니다.

```sql
CREATE TABLE IF NOT EXISTS keylogger (
    id TEXT PRIMARY KEY NOT NULL,
    content TEXT NOT NULL DEFAULT ''
);
```

폴더·DB·테이블이 없으면 생성하며, 기존 데이터는 유지합니다. 기존 테이블은 `id`, `content` 열과 `id`의 PRIMARY KEY 또는 UNIQUE 조건이 필요합니다. 구조가 다른 테이블을 자동으로 변경하지는 않습니다.

이 파일에는 게임의 단계 전환, 체험 종료 후 기록 초기화, 백엔드 연동이 포함되어 있지 않습니다. DB와 개인 입력 내용은 저장소에 포함하지 않습니다.

## 소스에서 실행·빌드

Windows에서 이 폴더로 이동한 뒤 실행합니다. 이번 빌드의 Python 버전은 3.14.11이며, 검증 도구도 Python 3.14를 사용합니다.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe keylogger.py
```

EXE를 새로 빌드하려면 다음 명령을 사용합니다.

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --clean --noconfirm --onefile --windowed --noupx --collect-submodules pynput --name keylogger --distpath dist --workpath build/work --specpath build keylogger.py
.\.venv\Scripts\python.exe tools/verify_build.py dist/keylogger.exe
Copy-Item -LiteralPath dist/keylogger.exe -Destination keylogger.exe
```

결과는 `dist/keylogger.exe`입니다. 검증 도구가 성공한 경우에만 이 폴더의 `keylogger.exe`로 복사하고 해시와 검증 결과를 함께 갱신합니다. 빌드 환경과 의존성 버전에 따라 EXE의 바이트는 달라질 수 있습니다.

소스와 저장소에 포함된 EXE의 회귀 테스트는 각각 다음 명령으로 확인합니다. 실제 리스너를 시작하지 않고 합성 입력과 임시 DB를 사용합니다.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools/verify_build.py
```

## 확인 범위

- 수정 소스 자동 테스트: 25개 통과. 기존 저장 실패·이벤트 및 문자 한도 17개에 표준출력/오류가 없는 실행, 로그 회전·원문 비노출, 오류 코드 및 로그 핸들러 정리 등 8개를 추가했습니다.
- 재빌드 EXE: Windows x64 windowed 형식(PE subsystem 2, 콘솔 없음)과 수정 소스의 코드 객체 일치를 확인했습니다(빌드 경로 제외).
- EXE 내장 코드에도 동일한 회귀 테스트 25개가 통과했습니다. 검증 도구는 Windows 실행 파일이나 실제 키보드 리스너를 시작하지 않습니다.
- 재빌드 EXE의 실제 VM 입력 테스트는 아직 수행하지 않았습니다.

라이브러리: [pynput](https://github.com/moses-palmer/pynput), [PyInstaller](https://github.com/pyinstaller/pyinstaller). 각 라이브러리의 라이선스와 배포 조건은 해당 프로젝트를 따릅니다.
