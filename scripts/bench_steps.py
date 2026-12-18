#!/usr/bin/env python
"""Time real steps on the phone through LiveKit, as the worker runs them. Prints ms per step."""
import asyncio, time, statistics, sys
from livekit import api, rtc
from phone_agent.device_rpc import LiveKitDevice
from phone_agent.runner import Runner
def find(screen, label):
    return next(e.id for e in screen.elements if e.label.split(",")[0].strip() == label)
async def main(rounds):
    tok = api.AccessToken("devkey","secret").with_identity("bench").with_grants(api.VideoGrants(room_join=True, room="phone-test")).to_jwt()
    room = rtc.Room(); await room.connect("ws://127.0.0.1:7880", tok)
    r = Runner(LiveKitDevice(room, "phone"))
    times = {"open": [], "tap General": [], "tap About": [], "tap back": []}
    for _ in range(rounds):
        t=time.perf_counter(); rep = await r.run("open Settings"); times["open"].append((time.perf_counter()-t)*1000)
        rep = await r.run("swipe up")
        t=time.perf_counter(); rep = await r.run(f"tap #{find(rep.screen,'General')}"); times["tap General"].append((time.perf_counter()-t)*1000)
        t=time.perf_counter(); rep = await r.run(f"tap #{find(rep.screen,'About')}"); times["tap About"].append((time.perf_counter()-t)*1000)
        assert any("Name" in e.label for e in rep.screen.elements), "About page not reached: " + " | ".join(e.label[:30] for e in rep.screen.elements[:12])
        t=time.perf_counter(); rep = await r.run(f"tap #{find(rep.screen,'General')}"); times["tap back"].append((time.perf_counter()-t)*1000)
        assert any(e.label.startswith("About") for e in rep.screen.elements), "back to General failed"
    for k,v in times.items(): print(f"{k:12s} median {statistics.median(v):5.0f} ms  {[round(x) for x in v]}")
    allt=[x for k,v in times.items() if k!="open" for x in v]; print(f"tap steps   median {statistics.median(allt):5.0f} ms")
    await room.disconnect()
asyncio.run(main(int(sys.argv[1]) if len(sys.argv)>1 else 3))
