"""End-to-end check of the LiveKit link with no phone and no model.

Starts nothing itself: run `livekit-server --dev` first. A fake phone joins as "phone"; a worker-side participant runs
commands through LiveKit RPC with the same Runner that the agent uses, and prints the round-trip times.
"""
import asyncio
import statistics
import sys
import time

from livekit import api, rtc

sys.path.insert(0, ".")
from phone_agent.device_rpc import LiveKitDevice  # noqa: E402
from phone_agent.device_server import serve_device  # noqa: E402
from phone_agent.runner import Runner  # noqa: E402
from tests.fake_phone import FakePhone  # noqa: E402

URL, KEY, SECRET, ROOM = "ws://127.0.0.1:7880", "devkey", "secret", "e2e"


def token(identity: str) -> str:
    return (api.AccessToken(KEY, SECRET).with_identity(identity)
            .with_grants(api.VideoGrants(room_join=True, room=ROOM)).to_jwt())


async def main() -> None:
    phone_room, worker_room, fake = rtc.Room(), rtc.Room(), FakePhone()
    await phone_room.connect(URL, token("phone"))
    serve_device(phone_room, fake)  # RPC handlers need a connected room
    await worker_room.connect(URL, token("worker"))
    await asyncio.sleep(0.5)
    device = LiveKitDevice(worker_room, "phone")
    times = []
    for _ in range(20):
        t = time.perf_counter()
        await device.observe()
        times.append((time.perf_counter() - t) * 1e3)
    print(f"observe RPC round trip: median {statistics.median(times):.1f} ms, max {max(times):.1f} ms (local server)")
    runner = Runner(device)
    report = await runner.run('type 1 "airport"\ntap 2')
    print("phone log:", fake.log)
    print(report.for_model())
    report = await runner.run("tap 3")
    print("risky:", report.stopped)
    assert fake.log == ["type Where to?", "tap Search"], fake.log
    await phone_room.disconnect()
    await worker_room.disconnect()
    print("E2E OK")


asyncio.run(main())
