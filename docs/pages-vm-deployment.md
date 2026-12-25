# Pages에서 COSMOHACK VM 체험 열기

상태: 코드와 설정 절차만 준비했다. 외부 HTTPS/WSS와 실제 VM 입력은 공개 주소에서 별도 검증해야 한다.

VM 디스크를 Cloudflare Pages에 업로드하지 않는다. Windows VMware Workstation에서 `COSMOHACK-Win11-Demo`를 실행하고, 브라우저는 인증된 noVNC 중계를 통해 화면과 입력을 주고받는다.

```text
참가자 브라우저
  → https://one-click-lcf.pages.dev (React, Pages Functions)
  → https://machine.tailnet.ts.net (Tailscale Funnel)
  → Windows/WSL 127.0.0.1:8081 (Nginx)
  → FastAPI + SQLite + websockify
  → Windows VMware 호스트 에이전트 + 전용 VNC
  → COSMOHACK-Win11-Demo
```

Pages Functions는 `/api/*`와 `/ws/desktop`만 Funnel로 중계한다. `UPSTREAM_ORIGIN`은 Funnel 주소이고, `ORIGIN_SHARED_SECRET`은 Nginx가 검사하는 비밀이다. 참가자에게는 Pages 주소만 알린다. 비밀이 없는 Funnel 직접 요청은 403으로 거부된다. FastAPI의 `PUBLIC_ORIGIN`은 참가자가 실제로 여는 Pages 주소여야 쿠키·CSRF·WebSocket 출처 검사가 일치한다.

## 1. 기존 로컬 환경 확인

[로컬 설정](local-setup.md)의 전용 VM, VMnet1, 게스트 데모, `clean` 스냅샷, 호스트 에이전트, WSL 비밀 파일과 로컬 화면 연결을 먼저 확인한다. Windows 호스트의 다른 연구 VM과 VNC 포트를 공유하지 않는다. WSL에서는 fork를 기존 팀 작업 사본과 분리한다.

```bash
git clone https://github.com/iamgyun/one-click.git ~/cosmohack/one-click-iamgyun
cd ~/cosmohack/one-click-iamgyun
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cd frontend && npm ci && npm run build && cd ..
install -d -m 700 var/local-secrets
install -m 600 ~/cosmohack/one-click/var/local-secrets/host-agent.token var/local-secrets/host-agent.token
install -m 600 ~/cosmohack/one-click/var/local-secrets/vnc-password var/local-secrets/vnc-password
```

마지막 두 줄은 이 PC의 기존 팀 작업 사본에 비밀 파일이 있을 때만 사용한다. 다른 환경에서는 [비밀 동기화 절차](local-setup.md)를 완료한 뒤 같은 파일 권한으로 준비한다. 값 자체는 출력하지 않는다.

## 2. WSL에서 Pages용 Funnel 설정 준비

아래 두 주소는 실제 값으로 바꾼다. 둘 다 끝에 `/`를 붙이지 않는다.

```bash
cd ~/cosmohack/one-click-iamgyun
funnel=https://machine.tailnet.ts.net
public=https://one-click-lcf.pages.dev
python3 infra/scripts/prepare-local-nginx.py --funnel-origin "$funnel" --public-origin "$public"
```

준비 스크립트는 `var/funnel-nginx/edge-secret.token`을 생성한다. 이 값은 WSL 내부와 Cloudflare의 Secret에만 저장하고 Git, 문서, 채팅에 넣지 않는다. 설정을 다시 준비해도 기존 비밀은 유지된다. Nginx 설정은 `127.0.0.1:8081`에서만 수신한다.

## 3. Cloudflare Pages 연결

GitHub의 `iamgyun/one-click` 저장소를 Pages에 연결한다. 빌드 설정은 Root directory `frontend`, Build command `npm run build`, Output directory `dist`이다. 프로젝트의 Production 환경에 다음을 설정한다.

| 이름 | 종류 | 값 |
| --- | --- | --- |
| `UPSTREAM_ORIGIN` | 일반 환경 변수 | `https://machine.tailnet.ts.net` |
| `ORIGIN_SHARED_SECRET` | 암호화된 Secret | WSL의 `var/funnel-nginx/edge-secret.token` 내용 |

비밀은 Cloudflare 대시보드에서 직접 입력한다. 설정 후 Pages를 재배포한다. 코드와 비밀의 이름이 맞지 않으면 Pages의 `/api/*`는 정상 동작하지 않는다.

## 4. API, Nginx, Funnel 실행

로컬 체험 중인 사용자가 없을 때 기존 로컬 API·Nginx를 정상 종료한다. WSL의 두 터미널에서 각각 저장소 루트로 이동해 실행한다. 주소는 2단계에서 사용한 실제 값으로 바꾼다.

```bash
cd ~/cosmohack/one-click-iamgyun
python3 infra/scripts/run-local-api.py --funnel-origin https://machine.tailnet.ts.net --public-origin https://one-click-lcf.pages.dev
```

```bash
cd ~/cosmohack/one-click-iamgyun
/usr/sbin/nginx -c "$PWD/var/funnel-nginx/nginx.conf" -g 'daemon off;'
```

Windows 관리자 PowerShell에서 기존 Funnel 경로와 충돌하지 않는지 확인하고 `tailscale funnel 8081`을 실행한다. 종료할 때 해당 창에서 Ctrl+C를 누른다. API 8000, VNC 5903, 호스트 에이전트 9000은 외부에 열지 않는다.

## 5. 공개 주소 검증

1. Funnel 주소의 `/api/availability`에 비밀 헤더 없이 접근하면 403이어야 한다.
2. Pages 주소의 `/api/availability`는 JSON을 반환해야 한다.
3. Pages 주소에서 체험을 시작해 브라우저 쿠키와 CSRF가 유지되는지 확인한다.
4. `/ws/desktop`이 연결되고 noVNC에 VM 화면이 나타나는지 확인한다.
5. 체험을 종료한 뒤 `clean` 스냅샷으로 복원되고 다음 참가자가 시작할 수 있는지 확인한다.

외부 주소는 URL을 아는 누구나 열 수 있다. 공개 시연 중에는 전용 체험 VM만 연결하고, 완료 후 Funnel을 중지한다.
