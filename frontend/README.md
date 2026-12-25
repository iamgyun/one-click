# ONECLICK frontend

React + Vite 소개 화면과 VM 체험 화면입니다. `Start experience`를 누르면 화면 자리와 서버 상태가 나타납니다. 서버가 준비되면 익명 세션을 만들고, 사용권을 받은 참가자 한 명에게 noVNC 화면을 연결합니다.

```bash
cd frontend
npm ci
npm run dev
npm run build
```

Cloudflare Pages 설정은 Root directory `frontend`, Build command `npm run build`, Output directory `dist`입니다. `functions/`는 `/api/*`와 `/ws/desktop`을 VM 중계 서버로 전달합니다. Production 환경에 `UPSTREAM_ORIGIN`과 `ORIGIN_SHARED_SECRET`을 설정해야 실제 VM 체험이 활성화됩니다. 비밀을 `VITE_*` 변수에 넣지 않습니다. 자세한 절차는 [Pages VM 배포](../docs/pages-vm-deployment.md)를 참고하세요.
