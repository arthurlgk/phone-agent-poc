import asyncio

import pytest

from phone_agent.runner import Runner
from tests.fake_phone import FakePhone

pytestmark = pytest.mark.asyncio


async def test_runs_lines_and_returns_new_screen():
    phone = FakePhone()
    r = Runner(phone)
    await r.observe()
    rep = await r.run('type 1 "airport"\ntap 2')
    assert phone.log == ["type Where to?", "tap Search"]
    assert rep.stopped is None and "UberXL $32" in rep.for_model()


async def test_risky_tap_needs_confirmation():
    phone = FakePhone()
    phone.page = "rides"
    r = Runner(phone)
    await r.observe()
    rep = await r.run("tap 3")
    assert rep.stopped.startswith("needs_confirmation") and phone.log == []
    rep = await r.run("tap 3", confirmed=True)
    assert phone.log == ["tap Request UberXL"]


async def test_barge_in_drops_queued_commands():
    phone = FakePhone()
    r = Runner(phone)
    await r.observe()
    task = asyncio.create_task(r.run('type 1 "airport"\nwait 300\ntap 2\nback'))
    await asyncio.sleep(0.1)
    r.cancel("user spoke")
    rep = await task
    assert phone.log == ["type Where to?"]
    assert "user spoke; skipped 2" in rep.stopped


async def test_bad_line_stops_run():
    r = Runner(FakePhone())
    rep = await r.run("tap 2\nfly away")
    assert "unknown command" in rep.stopped


async def test_duplicate_call_runs_once():
    phone = FakePhone()
    r = Runner(phone)
    await r.observe()
    a, b = await asyncio.gather(r.run("tap 2"), r.run("tap 2"))
    assert phone.log == ["tap Search"] and a is b


async def test_same_text_on_a_new_screen_runs_again():
    phone = FakePhone()
    r = Runner(phone)
    await r.observe()
    await r.run('type 1 "airport"')
    await r.run("tap 2")   # home: Search -> rides screen
    await r.run("tap 2")   # rides: UberXL row, a new screen, so not a duplicate
    assert phone.log[-2:] == ["tap Search", "tap UberXL $32"]
