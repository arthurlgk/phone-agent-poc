"""A fake test runner on 127.0.0.1:8100 for the app in the iOS Simulator, plus a check that plays the agent.

1. livekit-server --dev   2. the token server (see ios/README.md)   3. python -m tests.fake_runner
Then tap Talk in the simulator. This joins the app's room as the agent and calls every device method.
"""

import asyncio
import os
from http.server import ThreadingHTTPServer
from threading import Thread

from livekit import api, rtc

from phone_agent.device_rpc import LiveKitDevice
from phone_agent.protocol import Command, compress
from tests.test_swift_parity import FakeRunner


async def main() -> None:
    srv = ThreadingHTTPServer(("127.0.0.1", 8100), FakeRunner)
    Thread(target=srv.serve_forever, daemon=True).start()
    async with api.LiveKitAPI() as lk:
        while not (rooms := [r.name for r in (await lk.room.list_rooms(api.ListRoomsRequest())).rooms
                             if r.name.startswith("phone-") and r.num_participants]):
            await asyncio.sleep(0.2)
    room = rtc.Room()
    heard = asyncio.Event()
    room.on("track_subscribed", lambda t, p, who: heard.set())
    token = (api.AccessToken().with_kind("agent").with_identity("agent-test")
             .with_grants(api.VideoGrants(room_join=True, room=rooms[0], agent=True, can_update_own_metadata=True)).to_jwt())
    await room.connect(os.environ["LIVEKIT_URL"], token)
    phone = LiveKitDevice(room, "phone")
    await asyncio.sleep(2)
    await room.local_participant.set_attributes({"lk.agent.state": "speaking"})
    screen = await phone.observe()
    print("observe:", len(screen.elements), "elements;", compress(screen).splitlines()[0])
    print("tap:", await phone.act(screen.snapshot_id, Command("tap", 3)), FakeRunner.calls[-1])
    print("stale id:", await phone.act(screen.snapshot_id, Command("tap", 99)))
    print("picture:", len(await phone.screenshot()), "bytes")
    for who, text in (("phone", "Open Settings and find Wi-Fi."), ("agent-test", "Wi-Fi is on. You are connected to Home.")):
        w = await room.local_participant.stream_text(topic="lk.transcription", sender_identity=who,
                                                     attributes={"lk.segment_id": who})
        await w.write(text)
        await w.aclose()
    print("microphone track:", heard.is_set())
    await asyncio.sleep(float(os.environ.get("STAY", "25")))
    await room.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
