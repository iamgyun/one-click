# One Click

QR로 접속해 실제 VM 화면을 조작하며 보안 위협과 대응 방법을 배우는 체험 게임입니다.

현재 React와 Vite로 만든 **시작·VM 준비·세션 화면**을 PC와 모바일에서 확인할 수 있습니다. 한국어와 영어를 전환하고 참가자 세션·noVNC 화면·종료 상태를 API에 연결합니다. 실제 호스트를 사용하는 체험은 배포 설정과 현장 검증 후 제공합니다.

VM에서는 **[ONECLICK 체험 진행 도구](scenarios/oneclick/README.md)**로 한 사건을 두 연구자의 시점에서 따라갑니다. 입력 유출을 발견한 재하가 계정을 보호하고, 서윤은 잠긴 공동 논문을 복구합니다. 퀴즈 10개의 선택을 결과표에서 복습한 뒤 키로거와 랜섬웨어 예방·대응 수칙을 확인합니다. [실행 파일](scenarios/oneclick/release/gamestart.exe), [가상 논문](scenarios/oneclick/release/props/report.txt), [기능 명세](scenarios/oneclick/docs/specification.md)와 [시나리오·대본](scenarios/oneclick/README.md#실행-파일과-설명-자료)을 제공합니다.

**FastAPI 백엔드와 익명 세션·단일 VM 사용권 관리**도 구현되어 있습니다. 설정·DB 마이그레이션, 참가자 쿠키·CSRF·Origin 검증, 사용권 배정과 화면 접속 인증에 더해 VM 준비 확인·활성화, 20분 만료·재접속 유예, 종료·복원 상태 관리를 제공합니다. 서버가 `/ws/desktop`의 실제 연결을 관리하고 종료를 확인한 뒤 호스트 에이전트에 복원을 요청합니다. 서버 측 게임 채점·결과 저장과 실제 VMware 통합 검증은 후속 작업입니다.

#7은 병합된 [Pages·VNC 중계 기반 #27](https://github.com/taehyeon-git/one-click/pull/27)과 [호스트 에이전트 #28](https://github.com/taehyeon-git/one-click/pull/28)을 연결합니다. 실제 VM 호출은 기본값으로 비활성화되어 있으며, [백엔드 실행 안내](backend/README.md)의 설정과 배포 검증을 마친 뒤 명시적으로 활성화합니다.

## MVP 범위

- QR로 접속해 하나의 사고 대응 미션을 시작합니다.
- 브리핑 → 의심 징후 조사 → 입력 유출 발견과 계정 보호 → 파일 잠금 위기 → 대응·복구 → 결과와 예방 수칙으로 이어집니다.
- 체험 VM **1대**, 동시 체험자 **1명**. 다른 참가자는 사용 중 안내를 확인합니다.
- 체험 종료 또는 제한 시간 만료 후 VM을 초기 스냅샷으로 복원합니다.
- 랜섬웨어 체험은 가짜 파일과 잠금 상태를 사용하는 시뮬레이션으로 구성합니다.
- 키로거 체험은 체험 앱의 지정 입력창과 예시 문자열만 사용합니다.
- 사용자 기기와 실제 개인 파일, 실제 비밀번호는 체험 대상에 포함하지 않습니다.

VMware 사용, 단일 체험 방식과 FastAPI 백엔드는 결정된 범위입니다. 화면 중계·호스트 구성과 Workstation Pro 사용은 구현을 위한 제안이며, VMware 제품 종류·버전과 팀별 개발 환경은 연결 작업에서 확인합니다.

## 기술 스택

| 영역 | 기술 | 역할 |
| --- | --- | --- |
| 프론트엔드 | React + Vite + noVNC | 게임 UI, VM 화면과 입력 |
| 백엔드 | Python 3.14 + FastAPI + SQLite + SQLAlchemy/Alembic | 설정·DB·익명 인증·단일 사용권·화면 인증, 결과는 후속 구현 |
| Python 도구 | uv 0.14.0 + pytest + Ruff | 의존성 잠금, 테스트, 코드 검사 |
| 웹 진입점 | Cloudflare Pages + Tailscale Funnel | 같은 Origin의 웹/API/WebSocket, edge secret 검증 |
| 화면 중계 | FastAPI WebSocket + 고정 TCP 릴레이 | 인증된 VNC 연결, 재접속 교체와 종료 확인 |
| VM | VMware Workstation Pro 가정 | 체험 데스크톱과 초기 스냅샷 |
| 호스트 관리 | Python 에이전트 + vmrun | 고정된 VM의 상태 조회와 초기화 |
| 서버 ↔ 호스트 | Tailscale 제안 | 사설 연결과 포트별 접근 제어 |

## 연결 구조

```mermaid
flowchart LR
    U[브라우저 · React/noVNC] <-->|HTTPS / WSS| N[Pages · Funnel]
    N <-->|API와 인증된 WebSocket| B[FastAPI]
    B <--> D[(SQLite)]
    B <-->|고정 사설 TCP| W[Windows loopback relay]
    W <-->|loopback VNC| V[VMware 호스트의 VNC]
    V <--> M[체험 VM 1대]
    B -->|인증된 관리 요청| A[호스트 에이전트]
    A --> R[vmrun]
    R --> M
```

화면 연결 대상은 VMware를 실행하는 **호스트 PC의 VNC 포트**입니다. VM 초기화 명령은 호스트 에이전트가 실행합니다. 세부 조건은 [구조 설계](docs/architecture.md)를 확인하세요.

## 팀원이 처음 할 일

1. 저장소를 복제합니다.

   ```bash
   git clone https://github.com/taehyeon-git/one-click.git
   cd one-click
   ```

2. [팀 역할과 작업 목록](docs/team-plan.md)에서 본인의 담당 이슈와 선행 작업을 확인합니다.
3. [협업 규칙](CONTRIBUTING.md)을 읽고, 담당 이슈의 작업 브랜치를 생성합니다.
4. [API 계약](docs/api.md)의 구현 완료 경로와 예정 경로를 구분해 프론트엔드와 백엔드의 연결 규격을 맞춥니다.
5. 프론트엔드는 [설치 및 실행 안내](frontend/README.md#로컬-실행), 백엔드는 [실행 안내](backend/README.md)를 따릅니다. 다른 앱을 처음 구성할 때는 담당 폴더에 실행 방법과 의존성 잠금 파일을 추가합니다.

### 프론트엔드 실행

저장소 루트에서 다음 명령을 실행한 뒤 [로컬 시작 화면](http://127.0.0.1:5173/)을 엽니다.

```bash
cd frontend
npm ci
npm run dev
```

시작 화면과 언어 전환은 API 서버나 VM 없이 확인할 수 있습니다.

### 백엔드 실행

Python 3.14와 uv 0.14.0을 준비한 뒤 저장소 루트에서 실행합니다.

```powershell
cd backend
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
uv sync --locked --dev
uv run --locked alembic upgrade head
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

위는 PowerShell 명령입니다. macOS/Linux는 `.env`가 없을 때 `cp .env.example .env`로 복사하고 같은 uv 명령을 실행합니다. 예시의 `COOKIE_SECURE=false`는 HTTP 루프백 개발 전용입니다. 운영 환경은 HTTPS와 `COOKIE_SECURE=true`가 필요합니다.

<http://127.0.0.1:8000/docs>에서 현재 API를 확인할 수 있습니다. [세션 생성·조회 예제](backend/README.md)는 VM 없이 실행할 수 있습니다. 기본 비활성 모드의 새 DB는 `RESETTING`을 유지합니다. `LIFECYCLE_ENABLED=true`로 단일 worker를 실행하면 자체 복원 작업의 성공을 확인한 뒤에만 참가자를 받습니다. 루트 `.env.example`은 서비스 연결 설계용이며 현재 로더가 읽지 않습니다. Docker Compose 실행 명령은 아직 제공하지 않습니다.

## 폴더

```text
one-click/
├── frontend/         # 게임 화면과 noVNC 연결
├── backend/          # 세션·사용권·결과 API
├── vm-agent/         # VMware 호스트의 관리 에이전트
├── infra/            # Nginx·사설망·배포 구성
├── scenarios/        # 체험 시나리오와 가짜 데이터 규칙
├── docs/             # 구조, API, 팀 작업, 시연 체크리스트
├── .github/          # 이슈·PR 템플릿과 프론트엔드·백엔드 CI
├── .env.example      # 향후 서비스 연결 설정 초안
└── CONTRIBUTING.md   # 협업 규칙
```

## 개발 순서

1. [M1](https://github.com/taehyeon-git/one-click/milestone/1): 개발 환경과 브라우저의 VM 화면 연결을 준비합니다.
2. [M2](https://github.com/taehyeon-git/one-click/milestone/2): 단일 사용권, 재접속, 종료와 자동 복원을 구현합니다.
3. [M3](https://github.com/taehyeon-git/one-click/milestone/3): 두 위협 체험을 하나의 사건과 결과 화면으로 연결합니다. M2와 병행합니다.
4. [M4](https://github.com/taehyeon-git/one-click/milestone/4): HTTPS·QR로 배포하고 [시연 체크리스트](docs/demo-checklist.md)를 검증합니다.

등록된 [17개 작업 이슈](https://github.com/taehyeon-git/one-click/issues)에서 범위, 완료 기준과 선행 작업을 확인할 수 있습니다. 마감일은 아직 지정하지 않았습니다.

## 문서

- [구조 설계와 세션 수명](docs/architecture.md)
- [API 계약과 구현 상태](docs/api.md)
- [프론트엔드 실행과 검증](frontend/README.md)
- [백엔드 실행과 검증](backend/README.md)
- [4인 역할 분담과 작업 목록](docs/team-plan.md)
- [체험 시나리오](scenarios/README.md)
- [시연 전 확인 사항](docs/demo-checklist.md)
- [기여와 PR 규칙](CONTRIBUTING.md)
