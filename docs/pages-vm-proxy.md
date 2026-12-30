# Cloudflare Pages에서 VM 화면 중계

PR #24의 noVNC 화면은 같은 출처의 `/api/*`와 `/ws/desktop`을 사용한다. `frontend/functions/`는 이 두 경로를 고정된 Tailscale Funnel 주소로 전달한다. VM 디스크나 스냅샷을 Pages에 업로드하지 않는다.

```text
참가자 브라우저 → Pages (React + Functions)
                 → HTTPS/WSS Funnel → 서버의 인증 프록시
                 → FastAPI + websockify → 전용 VMware VM
```

## Pages 설정

Git 연동 Pages 프로젝트의 루트 디렉터리를 `frontend`, 빌드 명령을 `npm run build`, 출력 디렉터리를 `dist`로 설정한다. Production 환경에 다음 두 값을 설정한다.

| 이름 | 종류 | 내용 |
| --- | --- | --- |
| `UPSTREAM_ORIGIN` | 환경 변수 | 고정된 `https://<기기>.<tailnet>.ts.net` Funnel Origin. 경로와 포트를 넣지 않는다. |
| `ORIGIN_SHARED_SECRET` | Secret | 서버의 인증 프록시와 공유하는 32자 이상의 임의 문자열. 공백·제어 문자가 없는 표시 가능한 ASCII만 허용한다. 저장소와 클라이언트 빌드에 넣지 않는다. |
| `VITE_INPUT_RECORDING_ENABLED` | 빌드 환경 변수 | 입력 기록이 없는 보고서 데모는 명시적으로 `false`로 설정한다. 입력 기록 이미지가 준비된 경우에만 `true`로 설정한다. 누락·오타는 동의 절차를 생략하지 않는다. |

Functions는 허용된 API 경로와 메서드만 전달하고, 브라우저가 보낸 `X-Edge-Secret`은 버린 뒤 서버에 저장된 Secret으로 덮어쓴다. `/ws/desktop`은 같은 출처의 WebSocket Upgrade만 전달한다. Funnel 앞의 프록시는 Secret이 없거나 다르면 거부하고, 백엔드의 `PUBLIC_ORIGIN`은 참가자가 여는 Pages Origin으로 설정해야 한다.

Windows 호스트에서는 고정 루프백 릴레이가 `127.0.0.1:5905`를 `127.0.0.1:5903`의 전용 VMware VNC로 전달한다. WSL 쪽 화면 브리지는 5905에 연결해야 한다. 이 루프백 경로는 WSL 2의 **mirrored 네트워킹 모드**를 전제로 한다. 기본 NAT 모드에서는 WSL의 `127.0.0.1`이 Windows 호스트의 루프백을 가리키지 않으므로 그대로 작동하지 않는다. NAT 환경은 별도의 사설 주소와 방화벽·전달 설정을 설계해야 하며, 이 릴레이를 공개 인터페이스에 바인딩해서 해결하지 않는다.

검증한 개발 환경은 Windows 11 Home 빌드 26300, WSL 2.6.3, Ubuntu 22.04.5 LTS이다. Windows의 `%USERPROFILE%\.wslconfig`에 아래 설정을 두고 WSL을 재시작한 뒤, Windows 릴레이가 실행된 상태에서 WSL 안에서 RFB 배너를 확인한다.

```ini
[wsl2]
networkingMode=mirrored
```

```bash
python3 -c "import socket; s=socket.create_connection(('127.0.0.1',5905),3); print(s.recv(12)); s.close()"
# 기대값: b'RFB 003.008\n'
```

현재 팀 백엔드에는 이 브리지 실행 코드가 없으므로 별도 연결 작업이 필요하다.

현재 팀 백엔드의 `/internal/desktop-auth`는 새 화면 연결을 인증하지만 실제 VM 준비·`ACTIVE` 전환, 화면 프록시, 종료·복원은 아직 연결되지 않았다. 20분 체험 제한도 후속 `ACTIVE` 전환 코드에서 만료 시각을 설정해야 적용된다. 이 파일의 추가만으로 공개 체험이 가능해지는 것은 아니다. 서버에서 #6·#7·#15의 수명 관리와 WebSocket 중계를 구현한 뒤 아래 순서로 확인한다.

1. Funnel의 `/api/availability`에 Secret 없이 요청하면 거부되는지 확인한다.
2. Pages의 `/api/availability`가 **HTTP 200**을 반환하고 JSON에 팀 백엔드 계약의 `state`와 `available` 필드가 있는지 확인한다. 오류 JSON도 응답할 수 있으므로 JSON 파싱 성공만으로 통과 처리하지 않는다.
3. 참가자 쿠키·CSRF가 Pages Origin에서 유지되고, `ACTIVE` 사용권만 `/ws/desktop`에 연결되는지 확인한다.
4. 종료 또는 만료 시 기존 WebSocket을 닫고 전용 VM을 검증된 스냅샷으로 복원한 뒤 `READY`로 돌아오는지 확인한다.

`npm run preview`는 정적 빌드만 실행한다. Functions의 로컬 시험에는 Pages 개발 서버 또는 `node --test tests/pages-proxy.test.mjs`를 사용한다.
