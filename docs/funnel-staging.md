# 선택 사항: 로컬 체험의 Funnel 공개 시연 준비

상태: **설정만 준비됨. 공개 URL, 모바일 HTTPS/WSS, QR 시연은 아직 검증하지 않았다.** 통합 시나리오와 운영 범위를 확정하기 전에는 Funnel을 켜지 않는다. 이 경로에서는 SQLite가 WSL에, COSMOHACK VM이 Windows 호스트의 VMnet1에 그대로 남는다. Funnel은 전용 웹 포트 8081만 전달하며 API 8000, VNC 5903, 호스트 에이전트 9000은 loopback에 둔다. 기본 로컬 웹 포트 8080과 분리했다.

```text
외부 브라우저 ── HTTPS/WSS ── Tailscale Funnel ── Windows/WSL loopback :8081
                                                     ├─ Nginx → React/FastAPI → WSL SQLite
                                                     └─ 인증된 noVNC → COSMOHACK VM
```

## 설정 준비

1. Windows에서 `tailscale status --json`의 `Self.DNSName`을 확인하고 끝의 점을 제외한 `machine.tailnet.ts.net` 이름을 적는다. `tailscale funnel status --json`으로 같은 장치에 이미 공개된 경로가 있는지 확인한다. 다른 서비스의 Funnel 설정을 덮어쓰지 않는다.
2. WSL 네이티브 `~/cosmohack/one-click` 사본에서 `frontend/dist`, 호스트 에이전트, `clean` 스냅샷, 비밀 파일과 로컬 `READY` 상태를 확인한다. 아래 주소는 **실제 장치 이름으로 교체**한다.

   ```bash
   cd ~/cosmohack/one-click
   origin=https://machine.tailnet.ts.net
   python3 infra/scripts/prepare-local-nginx.py --funnel-origin "$origin"
   ```

   준비 도우미는 기존 `var/local-nginx` 설정을 보존하고 별도 `var/funnel-nginx` 설정을 만든다. 전용 Nginx는 `127.0.0.1:8081`에서만 수신한다. 이 설정이 실행되지 않으면 Funnel 대상 포트에 서비스가 없어 공개 연결이 실패한다. 익명 세션 발급과 체험 시작에는 전 참가자 합산 요청 제한을 둔다. Funnel에서 들어오는 연결이 모두 로컬 주소로 보일 수 있기 때문이다. 출처는 정확한 `https://machine.tailnet.ts.net` 형태여야 한다.

3. 실제 공개 시연을 결정한 뒤, 현재 로컬 API·Nginx를 정상 종료하고 두 WSL 터미널에서 각각 다음을 실행한다. 기존 체험이 진행 중일 때는 전환하지 않는다. 두 번째 터미널도 저장소 디렉터리에서 실행한다.

   API 터미널: `python3 infra/scripts/run-local-api.py --funnel-origin https://machine.tailnet.ts.net`

   Nginx 터미널: `/usr/sbin/nginx -c "$PWD/var/funnel-nginx/nginx.conf" -g 'daemon off;'`

4. Windows의 **관리자 PowerShell**에서 기존 Funnel 경로와 충돌하지 않는 것을 확인한 뒤 `tailscale funnel 8081`을 **포그라운드**에서 실행한다. 최초 사용 시 Tailscale의 HTTPS·Funnel 웹 승인 절차가 필요할 수 있다. 공개를 끝낼 때 그 창에서 Ctrl+C로 중지한다. [Tailscale 공식 절차](https://tailscale.com/docs/reference/examples/funnel), [Funnel 요구 조건](https://tailscale.com/docs/features/tailscale-funnel).

5. 휴대폰 셀룰러 연결에서 공개 HTTPS 주소를 열어 익명 시작, WSS 화면 연결, 가상 입력, 종료 후 `READY` 복귀를 확인한다. URL을 아는 누구나 페이지에 접근할 수 있으므로 시연 시간에만 켠다. 이 확인 전에는 외부 접속 완료로 표시하지 않는다.

로컬 모드로 돌아갈 때는 Funnel을 중지하고 API·Nginx를 종료한 뒤 [로컬 설정 절차](local-setup.md)의 기본 명령으로 다시 실행한다. `--funnel-origin`이 없는 기본 모드는 계속 `http://127.0.0.1:8080`을 사용한다.
