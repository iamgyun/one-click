# 화면 연결 교체와 프론트엔드 인계

담당: HuminKang. 이 문서는 PR #29의 백엔드 종료 계약과 프론트엔드 후속 작업을 설명합니다. `frontend/src/experience/Desktop.jsx`의 자동 재접속 처리는 이번 백엔드 변경에 포함되지 않았습니다. 프론트엔드 수정 전에는 같은 사용권으로 연 두 탭이 서로 화면 연결을 끊고 다시 접속할 수 있습니다.

## 종료 계약

| 상황 | WebSocket close code | reason | 프론트엔드 처리 |
| --- | --- | --- | --- |
| 같은 `lease_id`의 새 연결이 아직 살아 있는 이전 연결을 교체 | `4001` | `DESKTOP_REPLACED` | 이전 탭의 자동 재접속 중단, 교체 안내와 수동 접속 버튼 표시 |
| 일반 VNC 연결 끊김, 서버의 화면 정리, 사용자 종료, 사용권 만료 | 기존 `1000` | 기존 빈 문자열 | 교체로 판단하지 않음. 현재 사용권 조회·인증과 기존 제한된 재시도 정책 유지 |
| 인증 실패 등 연결 거부 | 기존 `1008` 또는 upgrade 전 HTTP 거부 | 기존 동작 | 기존 인증 오류 처리 유지 |

`4001`은 화면 교체 전용 코드이며 프론트엔드 분기의 기준입니다. `DESKTOP_REPLACED`는 고정된 진단 문자열이며 번역할 사용자 안내 문구는 프론트엔드에서 정합니다. 이미 닫힌 연결을 치우는 경우나 다른 사용권에 대한 화면 정리는 교체 신호가 아닙니다. 새 연결은 이전 TCP와 WebSocket 종료 확인 후에만 등록됩니다.

교체 신호는 같은 사용권의 다른 연결 요청 때문에 이전 연결을 중단했다는 뜻입니다. 새 연결의 VNC handshake 성공이나 화면 준비 완료까지 보장하지 않습니다.

이전 연결이 Origin·쿠키·사용권 인증을 통과하고 registry에 등록됐지만 아직 WebSocket upgrade를 기다리는 중이어도, 교체되는 경우에는 close frame 전달만을 위해 upgrade한 뒤 `4001 / DESKTOP_REPLACED`로 종료합니다. 이 경로에서는 VNC 데이터를 중계하지 않으며 upgrade와 close를 합쳐 기존 1.5초 종료 제한을 적용합니다. 따라서 프론트엔드는 noVNC의 `connect` 이벤트를 한 번도 받지 않은 연결에서도 native `4001`을 확인해야 합니다.

인증 실패 등 registry 등록 전의 실제 handshake 거부는 기존 동작을 유지합니다. 이때 브라우저에는 HTTP 거부(예: 403) 대신 일반 WebSocket 실패(예: 1006)로 보일 수 있고, 교체 전용 `4001`은 보내지 않습니다. 모든 실패가 `1008` 이벤트로 도착한다고 가정하지 않습니다. `1000`, `CloseEvent.wasClean`, noVNC의 `detail.clean`도 화면 교체 여부를 나타내지 않습니다.

## noVNC 1.7.0 연결 방법

현재 사용하는 noVNC 1.7.0은 `disconnect` 이벤트의 `detail`에 `clean`만 제공합니다. `detail.code`나 `detail.reason`은 제공하지 않습니다. 서버의 종료 코드를 읽으려면 native `WebSocket`의 `close` 이벤트를 관찰해야 합니다.

공개 생성자 `new RFB(target, urlOrChannel, options)`는 URL 외에 `WebSocket`도 받습니다. 직접 생성한 소켓의 native `close` listener를 **RFB 생성 전에 등록**하면, noVNC가 자신의 `onclose`를 통해 `disconnect` 이벤트를 발생시키기 전에 교체 여부를 저장할 수 있습니다. 내부 필드인 `rfb._sock`에는 접근하지 않습니다.

근거: [noVNC 1.7.0 공개 API](https://github.com/novnc/noVNC/blob/v1.7.0/docs/API.md), [RFB 생성자·종료 이벤트 구현](https://github.com/novnc/noVNC/blob/v1.7.0/core/rfb.js), [native WebSocket 이벤트 연결](https://github.com/novnc/noVNC/blob/v1.7.0/core/websock.js).

## 적용 예시

아래는 기존 `Desktop.jsx`의 effect 안에 맞춰 적용할 연결 부분의 예시입니다. 기존 접속 정보 요청, URL 검증, 인증 실패 처리와 재시도 횟수 제한을 유지하면서 합쳐야 합니다. `replaced` 상태의 안내·버튼과 명시적 재접속 동작은 별도로 추가해야 합니다.

```jsx
// 기존 effect의 cancelled, rfb, reconnectTimer, attempts를 함께 사용합니다.
const DESKTOP_REPLACED = 4001;
let activeAttempt;
let replacementHeld = false;

function scheduleReconnect() {
  if (cancelled || replacementHeld || reconnectTimer) return;
  if (attempts >= RETRY_DELAYS.length) {
    onConnection('disconnected');
    return;
  }
  onConnection('reconnecting');
  reconnectTimer = window.setTimeout(() => {
    reconnectTimer = undefined;
    if (!cancelled && !replacementHeld) connect();
  }, RETRY_DELAYS[attempts++]);
}

function installClient(RFB, url, access) {
  if (cancelled || replacementHeld || !targetRef.current) return;
  const socket = new WebSocket(url, ['binary']);
  const attempt = { socket, replaced: false };
  activeAttempt = attempt;

  // RFB 생성보다 먼저 등록해야 아래 disconnect handler가 값을 볼 수 있습니다.
  socket.addEventListener('close', event => {
    if (cancelled || activeAttempt !== attempt) return;
    attempt.replaced = event.code === DESKTOP_REPLACED;
    if (attempt.replaced) {
      replacementHeld = true;
      window.clearTimeout(reconnectTimer);
      reconnectTimer = undefined;
    }
  }, { once: true });

  let client;
  try {
    client = new RFB(targetRef.current, socket, {
      credentials: access.vnc_credentials,
      shared: false,
    });
  } catch (error) {
    if (activeAttempt === attempt) activeAttempt = undefined;
    if (socket.readyState < WebSocket.CLOSING) socket.close();
    throw error; // 기존 connect()의 catch에서 처리합니다.
  }
  rfb = client;
  client.scaleViewport = true;

  const isCurrent = () => (
    !cancelled && activeAttempt === attempt && rfb === client
  );
  client.addEventListener('connect', () => {
    if (!isCurrent()) return;
    attempts = 0;
    onConnection('connected');
  });
  client.addEventListener('disconnect', () => {
    if (!isCurrent()) return;
    rfb = undefined;
    activeAttempt = undefined;
    if (attempt.replaced) {
      onConnection('replaced');
      return; // 교체된 탭에서 자동으로 새 접속을 시도하지 않습니다.
    }
    scheduleReconnect();
  });

  function rejectConnection() {
    if (!isCurrent()) return;
    rfb = undefined;
    activeAttempt = undefined;
    onConnection('authFailed');
    client.disconnect();
  }
  client.addEventListener('securityfailure', rejectConnection);
  client.addEventListener('credentialsrequired', rejectConnection);
}

// connect()의 접속 정보 요청·검증이 끝난 곳에서 기존 new RFB(...) 대신 호출:
// installClient(RFB, url, access);

// 기존 effect cleanup에는 다음 처리를 합칩니다.
// cancelled = true;
// window.clearTimeout(reconnectTimer);
// const previous = activeAttempt;
// activeAttempt = undefined;
// rfb?.disconnect();
// if (previous?.socket.readyState < WebSocket.CLOSING) previous.socket.close();
```

`attempt.replaced`는 각 연결 시도에 속합니다. 이전 소켓의 늦은 이벤트가 새 연결의 상태를 바꾸지 않도록 `activeAttempt`와 `rfb`를 모두 확인합니다. `replacementHeld`는 교체된 effect의 자동 재시도와 이미 예약된 timer를 막습니다. `connect()` 시작과 비동기 접속 정보 요청 완료 후에도 `cancelled`와 `replacementHeld`를 확인합니다.

noVNC가 전달받은 소켓의 `binaryType`을 설정합니다. native 소켓 생성 시 `['binary']`를 제안하면 백엔드는 `binary` subprotocol로 응답하고 기존 바이너리 RFB 중계를 사용합니다. 교체 안내는 native close listener에서 기록한 값을 noVNC disconnect handler가 읽는 순서를 유지해야 합니다.

## 안내와 수동 복귀

교체된 탭에는 예를 들어 “다른 탭의 화면 접속 요청으로 이 연결이 중단되었습니다. 이 탭에서 다시 연결하려면 버튼을 누르세요.”와 “이 탭에서 다시 연결” 버튼을 표시합니다. 이 버튼은 사용자의 명시적 선택으로 기존 사용권에 다시 접속합니다. 상대 탭의 연결이 교체되면 그 탭은 자동으로 되돌아오지 않아야 합니다.

한 가지 방법은 부모의 명시적 재접속 횟수를 `Desktop`의 key에 포함해 클릭 시에만 remount하는 것입니다. 예: ``key={`${leaseId}:${desktopReconnectIndex}`}``. 기존 `connectDesktop()`처럼 같은 `lease_id`를 다시 상태에 설정하는 것만으로는 현재 `Desktop`이 remount되지 않을 수 있으므로 버튼과 연결 시도 생성을 함께 배선해야 합니다. 기존 사용권·동의·인증 조건을 확인하고 `/api/session/desktop-access`를 다시 요청합니다.

교체 알림을 받았다는 이유로 `/api/session/end`를 호출하거나 참가자 쿠키를 삭제하지 않습니다. 새로운 체험을 시작하거나 사용권·전체 체험 시간을 연장하지도 않습니다. 기존 현재 상태 polling을 계속해 사용자 종료·만료는 서버의 상태에 따라 표시합니다. 화면 새로고침과 명시적 수동 복귀는 새로운 연결 의사로 취급할 수 있습니다.

## 프론트엔드 완료 확인

- [ ] 같은 쿠키·사용권의 A 탭에서 연결한 뒤 B 탭에서 “VM에 연결”을 누르면 A만 `4001 / DESKTOP_REPLACED`를 받습니다. B를 열어 두기만 하면 A가 유지되고, 연결을 넘긴 뒤에는 B가 재시도 간격을 여러 번 지나도 안정적으로 연결되어 있습니다.
- [ ] A가 인증·등록 후 아직 VNC 연결이나 upgrade를 기다릴 때 B가 접속해도 A는 `4001`을 인식해 멈춥니다. noVNC `connect` 이벤트 수신 여부를 교체 판별의 조건으로 삼지 않습니다.
- [ ] A는 교체 안내를 표시하고 자동 timer·추가 화면 접속 요청을 만들지 않습니다. 이전 noVNC client의 늦은 이벤트도 B 또는 A의 새 연결 상태에 영향을 주지 않습니다.
- [ ] A의 수동 복귀 버튼을 누르면 같은 사용권으로 다시 접속하며 B는 교체 안내 상태가 됩니다. 두 탭이 자동으로 제어권을 주고받지 않습니다.
- [ ] 일반 네트워크 단절·VNC EOF·일반 `1000` 종료를 교체로 처리하지 않습니다. 기존 재시도 제한과 현재 상태 조회·인증 오류 처리가 유지됩니다.
- [ ] 새로고침과 정상적인 연결 복구가 현재 사용권의 만료 시각 안에서 동작하며, 만료·사용자 종료 후에는 기존 서버 거부와 상태 조회에 따라 정리됩니다.
- [ ] React StrictMode 초기 cleanup, 인증 실패, component unmount, RFB 생성 실패에서 timer와 native 소켓이 남지 않습니다.
- [ ] noVNC `disconnect`에 `detail.code`가 있다고 가정하는 mock 대신 native `close` → noVNC `disconnect` 순서를 재현하는 검증을 포함합니다. 이 검증에는 실제 VM이 필요하지 않습니다.

이 계약은 수신한 교체 close frame을 기준으로 동작합니다. 네트워크 단절로 close frame 자체를 받지 못한 경우까지 이전 탭의 접속을 영구 금지하는 연결 세대·ticket 계약은 이번 변경 범위에 포함하지 않습니다.
