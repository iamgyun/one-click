"""Smoke-check local Nginx routing and unauthenticated WebSocket denial."""

from __future__ import annotations

import httpx


ORIGIN = "http://127.0.0.1:8080"


def main() -> None:
    with httpx.Client(base_url=ORIGIN, timeout=5) as client:
        page = client.get("/")
        assert page.status_code == 200 and "ONE CLICK" in page.text, "frontend route failed"

        availability = client.get("/api/availability")
        assert availability.status_code == 200, "API route failed"
        assert availability.json()["vm_status"] in {"ERROR", "READY", "PREPARING", "ACTIVE", "RESETTING"}

        blocked = client.get("/internal/desktop-auth")
        assert blocked.status_code == 404, "internal route is public"

        websocket = client.get(
            "/ws/desktop?lease_id=invalid",
            headers={"Origin": ORIGIN, "Connection": "Upgrade", "Upgrade": "websocket"},
        )
        assert websocket.status_code in {401, 403}, "unauthenticated WebSocket was not denied"

        browser = client.post("/api/browser-session", headers={"Origin": ORIGIN})
        assert browser.status_code == 200 and browser.json().get("csrf_token"), "browser session failed"
        current = client.get("/api/session/current")
        assert current.status_code == 200, "browser cookie was not proxied"
    print("Local Nginx routing and auth smoke check passed")


if __name__ == "__main__":
    main()
