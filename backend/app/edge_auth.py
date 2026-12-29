import secrets

from starlette.datastructures import Headers

from app.errors import error_response


class EdgeSecretBoundary:
    def __init__(self, app, secret: str):
        self.app, self.secret = app, secret.encode()

    async def __call__(self, scope, receive, send):
        if (
            self.secret
            and scope["type"] in {"http", "websocket"}
            and (scope["path"].startswith("/api/") or scope["path"] == "/ws/desktop")
        ):
            values = Headers(scope=scope).getlist("x-edge-secret")
            if len(values) != 1 or not secrets.compare_digest(values[0].encode(), self.secret):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    await error_response(403, "EDGE_FORBIDDEN", "허용되지 않은 연결입니다.")(
                        scope, receive, send
                    )
                return
        await self.app(scope, receive, send)
