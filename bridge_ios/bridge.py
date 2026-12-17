"""Stage 1 iOS bridge: runs on the Mac, joins the LiveKit room as the phone, and drives the iPhone through WDA.

Run:  python -m bridge_ios.bridge --room phone-test --wda http://127.0.0.1:8100
Env:  LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os

from livekit import api, rtc

from phone_agent.device_server import serve_device
from phone_agent.protocol import EVENT_TOPIC

from .wda import WDA

log = logging.getLogger("bridge-ios")


async def main(room_name: str, identity: str, wda_url: str, poll_s: float) -> None:
    wda = WDA(wda_url)
    await wda.start()
    log.info("WDA session %s, screen %sx%s", wda.session, *wda.size)

    token = (api.AccessToken(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
             .with_identity(identity).with_name("iPhone")
             .with_grants(api.VideoGrants(room_join=True, room=room_name)).to_jwt())
    room = rtc.Room()

    await room.connect(os.environ["LIVEKIT_URL"], token)
    serve_device(room, wda)  # RPC handlers need a connected room
    log.info("joined room %s as %s", room_name, identity)

    if poll_s <= 0:  # the worker reads the screen when it needs it; a poll only competes with it on WDA
        await asyncio.Event().wait()
    last = ""
    while True:  # tell the worker when the screen changes, so it can drop stale plans
        try:
            screen = await wda.observe()
            if screen.snapshot_id != last:
                last = screen.snapshot_id
                await room.local_participant.publish_data(
                    json.dumps({"type": "screen_changed", "snapshot_id": last}), topic=EVENT_TOPIC)
        except Exception as exc:  # noqa: BLE001 - keep the bridge alive across WDA hiccups
            log.warning("poll failed: %s", exc)
        await asyncio.sleep(poll_s)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--room", default="phone-test")
    p.add_argument("--identity", default="phone")
    p.add_argument("--wda", default="http://127.0.0.1:8100")
    p.add_argument("--poll", type=float, default=0, help="seconds between screen-change checks; 0 = off")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    asyncio.run(main(a.room, a.identity, a.wda, a.poll))
