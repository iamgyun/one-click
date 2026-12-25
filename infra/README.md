# 공개 Ubuntu 서버 배포 기반

상태: **설정 초안, 실제 배포 전**. 아직 도메인·공개 Ubuntu VM·VMware 호스트의 Tailscale 주소가 없다. 이 디렉터리는 팀 앱을 그 환경에 올릴 때 사용할 Nginx, systemd, 환경 변수 예시다. 로컬 VMware Workstation의 Windows VM은 체험 대상이며 공개 웹 서버가 아니다.

```text
참가자 브라우저 ── HTTPS/WSS 443 ── Nginx ── 정적 React 파일
                                      ├─ /api/* → FastAPI 127.0.0.1:8000 → SQLite
                                      └─ /ws/desktop → 인증 확인 → websockify 127.0.0.1:6080
                                                                    ↓ Tailscale
                                               Tailscale Serve TCP → VMware 로컬 VNC :5903
FastAPI ── Tailscale ── VMware 호스트 에이전트 :9000
```

공개 서버에서 외부에 여는 포트는 인증서 발급용 **80/TCP**와 서비스용 **443/TCP**뿐이다. API 8000, websockify 6080, SQLite 파일은 서버 내부에만 둔다. COSMOHACK VNC, 사설 TCP 중계와 에이전트 9000은 VMware 호스트의 Tailscale 연결에서 **이 웹 서버만** 접근할 수 있게 제한한다. 참가자 브라우저는 사설망에 직접 들어가지 않는다.

## COSMOHACK VNC 포트와 사설 중계

기존 연구 VM의 `127.0.0.1:5901`·`127.0.0.1:5902`와 암호·MCP 설정은 COSMOHACK에 재사용하지 않는다. COSMOHACK VM 전용 VNC 포트는 **5903**으로 잡고, VMware 호스트의 `vm-agent`는 `VNC_PORT=5903`으로 이 로컬 리스너의 상태를 확인한다. 이 호스트에서는 전용 VNC 리스너와 WSL RFB 응답, 로컬 브라우저 noVNC 화면·마우스 입력을 확인했다. 공개 서버·사설 중계는 아직 구축·검증하지 않았다.

VMware VNC가 `127.0.0.1:5903`에서만 수신한다면 웹 서버는 호스트의 Tailscale IP로 그 포트에 직접 연결할 수 없다. 이때 [Tailscale Serve의 사설 TCP 포워더](https://tailscale.com/docs/reference/tailscale-cli/serve)를 호스트에 구성한다. 예시 `tailscale serve --tcp=5903 tcp://127.0.0.1:5903`은 tailnet 포트 5903을 호스트 로컬 포트 5903으로 전달한다. `infra/backend.env.example`의 `VNC_HOST`는 호스트의 Tailscale IP, `VNC_PORT=5903`은 **tailnet에서 접속할 포트**다. Tailnet ACL은 공개 Ubuntu 서버 노드만 이 포트에 접근하도록 제한한다. Tailscale Serve는 Funnel과 달리 공개 인터넷용이 아니다.

호스트 에이전트도 [실행 도우미](../vm-agent/Run-CosmoHostAgent.ps1)가 `127.0.0.1:9000`에만 바인딩한다. 공개 Ubuntu 서버에서 관리 요청을 보내려면 별도로 `tailscale serve --tcp=9000 tcp://127.0.0.1:9000`을 설정하고 `HOST_AGENT_BASE_URL=http://<호스트-Tailscale-IP>:9000`을 사용한다. Tailnet ACL은 **Ubuntu 서버 노드만** 5903과 9000에 접근하도록 제한하고 `tailscale serve status`에서 두 포워더를 확인한다. 두 포트를 다르게 정할 수도 있다. 예를 들어 `tailscale serve --tcp=15903 tcp://127.0.0.1:5903`이라면 호스트 `vm-agent`의 `VNC_PORT`는 로컬 **5903**을 유지하고, 웹 서버 백엔드의 `VNC_PORT`는 tailnet 쪽 **15903**으로 바꾼다. 어느 경우든 VNC 암호는 COSMOHACK 전용으로 분리한다. 이 중계와 ACL은 실제 호스트·서버에서 아직 적용하거나 접속 검증하지 않았다.

## 파일과 계약

| 파일 | 역할 |
| --- | --- |
| `nginx/oneclick.bootstrap.conf.template` | 첫 인증서 발급 전 HTTP 요청을 ACME 경로로만 수용 |
| `nginx/oneclick.conf.template` | HTTPS, React 정적 파일, `/api/*`, 인증된 `/ws/desktop` 라우팅 |
| `nginx/oneclick-internal-auth.conf.example` | Nginx 내부 인증 헤더의 비밀 값 예시 |
| `systemd/oneclick-api.service` | FastAPI 한 인스턴스와 백엔드 소유 websockify 자식 프로세스 실행 |
| `backend.env.example` | Git에 올리지 않을 실제 환경 파일의 서식 |

FastAPI 실행 대상은 `backend.main:app`이다. React 빌드는 `/srv/oneclick/current/frontend/dist`에 둔다. 앱과 웹소켓의 경로는 [API 계약](../docs/api.md)을 따른다. Nginx는 `/ws/desktop` 연결 **직전**에 `GET /internal/desktop-auth`로 인증 하위 요청을 보낸다. 원본 Cookie, Origin, URI와 서버 내부 토큰 `X-Internal-Auth`를 전달한다. 백엔드가 2xx를 반환한 경우에만 연결하고, 401/403 또는 백엔드 장애는 연결을 거부한다. `/internal/*`은 외부에서 직접 열 수 없다. `limit_conn`은 사용권 ID당 활성 WebSocket을 하나로 제한한다. 기존 탭의 연결이 닫히기 전 새 탭의 연결은 429로 거부될 수 있다.

공개 Nginx 설정은 IP별로 익명 `POST /api/browser-session`을 분당 10건(즉시 요청 60건), `POST /api/session/start`를 분당 6건(즉시 요청 12건)으로 제한하며 초과 시 429를 반환한다. 같은 공인 IP를 공유하는 행사장에서는 실제 참가자 수를 고려해 이 값을 조정한다. 상태 조회, 결과 조회, 화면 WebSocket에는 이 요청 제한을 적용하지 않는다.

이 검사는 연결 시점에만 수행된다. 백엔드가 websockify 자식 프로세스를 소유하고 사용권 만료·종료 시 이를 닫아 기존 연결이 종료됐음을 확인한 뒤 VM 초기화를 시작해야 한다. 이 절차를 검증하기 전에는 다인원 공개 시연을 완료로 표시하지 않는다.

Linux에서는 API가 갑자기 종료돼도 `websockify` 자식이 함께 종료되도록 부모 종료 신호를 설정했다. 로컬 WSL 재시작에서 중계 포트 6080 해제와 다음 시작의 `READY` 복귀를 확인했다. 공개 systemd 서비스의 재시작과 호스트 에이전트 재시작은 별도로 검증한다.

## WSL2 로컬 통합 실행

Windows VMware 호스트와 WSL2 Ubuntu 22.04를 같은 PC에서 사용할 때는 공개 도메인 없이 loopback `http://127.0.0.1:8080`에서 전체 웹 경로를 점검할 수 있다. 현재 로컬 작업 사본은 `~/cosmohack/one-click`에 있고 메인 SQLite는 이 사본의 `var/oneclick.sqlite3`에 있다. Windows 호스트 에이전트의 작업 기록 SQLite는 별도 파일이며, VM 이미지나 가짜 파일 잠김 표시를 메인 DB에 저장하지 않는다. Ubuntu의 `nginx-core`가 필요하며, `nginx-light`에는 이 설정의 `limit_conn` 모듈이 빠질 수 있다.

1. WSL 사본에서 `python3 -m venv .venv`와 `.venv/bin/pip install -r backend/requirements-dev.txt`를 실행한다. `frontend`에서 `npm ci`, `npm run build`를 실행한다.
2. 저장소 루트에서 `python3 infra/scripts/prepare-local-nginx.py`를 실행한다. 이 스크립트는 Git이 무시하는 `var/local-nginx`에 내부 인증 토큰과 Nginx 설정을 0600 권한으로 만들고 구문을 검사한다. 토큰을 채팅이나 프론트엔드 변수에 복사하지 않는다.
3. 첫 번째 WSL 터미널에서 `python3 infra/scripts/run-local-api.py`를 실행한다. 두 번째 터미널에서 `/usr/sbin/nginx -c "$PWD/var/local-nginx/nginx.conf" -g 'daemon off;'`를 실행한다. 기본 Nginx 서비스는 이 로컬 설정과 별개로 중지해 둔다.
4. `http://127.0.0.1:8080`을 열고 `.venv/bin/python infra/scripts/smoke-local.py`로 정적 화면, API, 내부 경로 차단, 비인증 WebSocket 차단을 확인한다. 현재 호스트 에이전트 사전 검사와 게스트 `/health`, `clean` 수동·자동 복원이 통과했고 `/api/availability`가 `READY`, `available: true`를 반환했다. 로컬 브라우저에서 익명 시작, noVNC 연결, 가짜 잠김 표시, 종료·복원, 재입장 초기 표시를 확인했다. 이 검증은 공개 서버의 Tailscale·HTTPS 연결을 대신하지 않는다.

로컬 Nginx는 `127.0.0.1:8080`에만 수신하며 TLS 인증서를 사용하지 않는다. 공개 서비스는 아래 HTTPS 구성을 사용한다.

별도 공인 서버 없이 로컬 체험을 임시로 외부에 보여 주는 선택 사항은 [Funnel 시연 준비](../docs/funnel-staging.md)를 따른다. Cloudflare Pages 화면에서 COSMOHACK VM을 연결하는 방법은 [Pages VM 배포](../docs/pages-vm-deployment.md)를 따른다. 기본 로컬 모드와 분리된 설정이며, 실제 공개 URL과 모바일 WSS 연결은 아직 검증하지 않았다.

## 실제 도메인·서버 확보 후 순서

1. Ubuntu 서버에 공인 IPv4를 할당하고 도메인의 `A` 레코드를 그 주소로 지정한다. IPv6를 사용하지 않으면 `AAAA` 레코드는 만들지 않는다. 클라우드 방화벽에서는 80/443만 공개하고 SSH는 운영자 주소로 제한한다.
2. 서버와 VMware Windows 호스트를 [Tailscale](https://tailscale.com/docs/how-to/connect-to-devices)로 연결한다. 호스트의 Tailscale IP를 `VNC_HOST`와 `HOST_AGENT_BASE_URL`에 쓴다. VNC가 loopback에만 바인딩됐다면 위 사설 TCP 중계를 설정하고, 그 tailnet 포트를 백엔드 `VNC_PORT`에 쓴다. VNC 중계와 에이전트는 서버만 접근하도록 ACL과 호스트 방화벽을 설정한다.
3. 서버에 Python 3.10 이상, Node 22.12 이상, `nginx-core`, Certbot, SQLite CLI를 설치한다. `/srv/oneclick/current`에 팀 코드를 배치하고 Python 가상환경에 `backend/requirements.txt`를 설치한다. `frontend`에서 `npm ci && npm run build`를 실행해 `frontend/dist`를 만든다. Ubuntu 22.04에서는 `python3 infra/scripts/check-nginx-template.py`로 두 설정 템플릿의 구문을 확인할 수 있다.
4. `oneclick` 시스템 사용자를 만들고 `backend.env.example`을 `/etc/oneclick/backend.env`로 복사해 실제 값으로 채운다. 파일은 root 소유 0600으로 둔다. `HOST_AGENT_TOKEN`, `VNC_PASSWORD`, `INTERNAL_AUTH_TOKEN`은 서로 다른 무작위 비밀 값이다. 이 값은 Git이나 `VITE_*` 프론트엔드 변수에 넣지 않는다. `WEBSOCKIFY_BIN`은 Python 가상환경의 실행 파일 경로를 지정한다.
5. `systemd/oneclick-api.service`를 `/etc/systemd/system/`에 복사하고 `systemctl daemon-reload`, `systemctl enable --now oneclick-api`를 실행한다. API와 백엔드가 관리하는 websockify는 loopback에만 바인딩한다.
6. `nginx -V 2>&1`에서 `--with-http_auth_request_module`을 확인하고 `--without-http_limit_conn_module`이 없는지 확인한다. `__DOMAIN__`을 실제 도메인으로 바꾼 `nginx/oneclick.bootstrap.conf.template`을 `/etc/nginx/sites-available/oneclick`에 설치하고 `sites-enabled`에 연결한다. `/var/www/letsencrypt`를 만든 뒤 `nginx -t`로 검사하고 Nginx를 시작한다. 이 단계에는 인증서가 없으므로 ACME 경로 이외의 요청은 503이다.
7. [Certbot webroot 방식](https://eff-certbot.readthedocs.io/en/stable/using.html#webroot)으로 도메인 인증서를 발급한다. 예: `certbot certonly --webroot -w /var/www/letsencrypt -d play.example.com` (실제 도메인으로 교체). 발급 후 `nginx/oneclick.conf.template`을 같은 경로에 설치하고 `nginx -t && systemctl reload nginx`를 실행한다. `scripts/reload-nginx-after-renewal.sh`를 `/etc/letsencrypt/renewal-hooks/deploy/`에 실행 가능하게 설치하고 `certbot renew --dry-run`을 확인한다.

`/etc/nginx/oneclick-internal-auth.conf`는 전체 HTTPS 설정을 켜기 **전**에 만든다. 예시 파일의 자리표시자를 무작위 값으로 바꾸고 root 소유 0600으로 두며, 같은 값을 백엔드의 `INTERNAL_AUTH_TOKEN`에 넣는다. 파일이 없으면 `nginx -t`가 실패하도록 `include`가 필수다. 비밀 값이 들어간 `nginx -T` 출력은 공유하지 않는다.

## 확인과 운영

- `curl -fsS https://실제-도메인/api/availability`로 API를 확인한다. 정적 페이지와 noVNC UI는 같은 HTTPS Origin에서 연다.
- 브라우저 세션 없이 `wss://실제-도메인/ws/desktop`에 연결해 **101 Switching Protocols가 나오지 않는지** 확인한다. 인증 백엔드를 중단한 상태에서도 WSS가 열리지 않아야 한다.
- 외부에서 `/internal/desktop-auth`는 404가 나와야 한다. 서버에서 `ss -lntp`로 8000·6080은 127.0.0.1에만 바인딩됐는지 확인한다. 연구 VM의 5901, COSMOHACK VNC·중계 포트와 에이전트 9000은 공개 인터넷에 열지 않는다.
- SQLite는 `/var/lib/oneclick/oneclick.sqlite3`에 둔다. 실행 중 백업은 `sqlite3 /var/lib/oneclick/oneclick.sqlite3 ".backup '/안전한-백업-경로/oneclick.sqlite3'"`처럼 SQLite 백업 명령으로 만들고 VM 외부에도 보관한다.
- 인증서, 데이터베이스, 환경 파일은 소스 저장소에 포함하지 않는다. 로그에도 쿠키, 내부 토큰, VNC 암호와 참가자 입력을 남기지 않는다.

백엔드·프론트엔드의 로컬 테스트와 Nginx 템플릿 구문 검사는 끝났다. 도메인·공개 서버가 없으므로 위 실제 네트워크 검증은 아직 수행하지 않았다.

## 참고

- [Nginx 인증 하위 요청](https://nginx.org/en/docs/http/ngx_http_auth_request_module.html)
- [Nginx WebSocket 중계](https://nginx.org/en/docs/http/websocket.html)
- [Certbot webroot와 갱신](https://eff-certbot.readthedocs.io/en/stable/using.html)
- [websockify](https://github.com/novnc/websockify)
