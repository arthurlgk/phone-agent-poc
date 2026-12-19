"""Sign-in service for the phone app: swaps an access code for a short-lived LiveKit token.

The app never holds a LiveKit secret. Each token opens one new room, for one phone, and sends the agent there.

Run:  python -m phone_agent.token_server
Env:  LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, APP_ACCESS_CODE (24+ characters), PORT (default 8080)
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import time
from datetime import timedelta

from aiohttp import web
from livekit import api

PHONE = "phone"
MAX_PER_MINUTE = 10  # sign-in tries, all callers together: one user, one phone


def make_token(agent_name: str) -> tuple[str, str]:
    room = f"phone-{secrets.token_hex(8)}"
    job = api.RoomAgentDispatch(agent_name=agent_name, metadata=json.dumps({"phone": PHONE, "user": PHONE}))
    token = (api.AccessToken().with_identity(PHONE).with_name("iPhone").with_ttl(timedelta(minutes=5))
             .with_grants(api.VideoGrants(room_join=True, room=room))
             .with_room_config(api.RoomConfiguration(max_participants=2, empty_timeout=30, departure_timeout=10,
                                                     agents=[job])))
    return room, token.to_jwt()


def make_app(access_code: str) -> web.Application:
    if len(access_code) < 24:
        raise SystemExit("APP_ACCESS_CODE must have 24 characters or more")
    tries: list[float] = []

    async def session(request: web.Request) -> web.Response:
        now = time.monotonic()
        tries[:] = [t for t in tries if now - t < 60]
        if len(tries) >= MAX_PER_MINUTE:
            return web.json_response({"error": "too many tries, wait a minute"}, status=429)
        tries.append(now)
        given = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not hmac.compare_digest(given.encode(), access_code.encode()):
            return web.json_response({"error": "wrong access code"}, status=401)
        room, token = make_token(os.environ.get("AGENT_NAME", "phone-agent"))
        return web.json_response({"url": os.environ["LIVEKIT_URL"], "room": room, "token": token},
                                 headers={"Cache-Control": "no-store"})

    async def health(_: web.Request) -> web.Response:
        return web.Response(text="ok")

    app = web.Application(client_max_size=1024)
    app.add_routes([web.post("/session", session), web.get("/healthz", health)])
    return app


if __name__ == "__main__":
    web.run_app(make_app(os.environ.get("APP_ACCESS_CODE", "")), port=int(os.environ.get("PORT", "8080")),
                access_log=None)
