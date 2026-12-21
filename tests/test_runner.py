import asyncio

import pytest

from phone_agent.protocol import DeviceUnavailable, Element, Screen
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


class SlowPage(FakePhone):
    """Shows "Sizing" for the first reads, like iPhone Storage."""

    def __init__(self, reads: int) -> None:
        super().__init__()
        self.left = reads

    async def observe(self) -> Screen:
        self.left -= 1
        row = Element(1, "StaticText", "iPhone, Sizing…") if self.left >= 0 else Element(1, "StaticText", "185 GB used")
        return Screen("ios", "Settings", 402, 874, [row])


async def test_waits_until_the_page_is_loaded():
    rep = await Runner(SlowPage(3), load_poll_s=0.01).run("home")
    assert rep.screen.elements[0].label == "185 GB used"


async def test_stops_waiting_after_the_limit_or_when_the_user_speaks():
    rep = await Runner(SlowPage(10**6), load_wait_s=0.05, load_poll_s=0.01).run("home")
    assert "still loading" in rep.for_model()
    r = Runner(SlowPage(10**6), load_wait_s=30, load_poll_s=10)
    task = asyncio.create_task(r.run("home"))
    await asyncio.sleep(0.05)
    r.cancel("user spoke")
    await asyncio.wait_for(task, 1)


class FrozenPhone(FakePhone):
    """The app on screen does not answer, until "home"."""

    frozen = True

    async def observe(self) -> Screen:
        if self.frozen:
            raise DeviceUnavailable("timeout")
        return await super().observe()


async def test_a_frozen_app_gives_the_model_a_way_out():
    phone = FrozenPhone()
    r = Runner(phone)
    rep = await r.run("tap 2")
    assert "run 'home'" in rep.for_model()
    phone.frozen = False
    assert (await r.run('type 1 "a"')).done == ["type #1 a"]


async def test_commands_that_waited_through_a_barge_in_do_not_run():
    phone = FakePhone()
    r = Runner(phone)
    await r.observe()
    first = asyncio.create_task(r.run("wait 100"))
    await asyncio.sleep(0.02)
    old = asyncio.create_task(r.run("tap 2"))
    await asyncio.sleep(0.02)
    r.cancel("user spoke")
    new = asyncio.create_task(r.run('type 1 "new"'))
    await asyncio.gather(first, old, new)
    assert phone.log == ["type Where to?"] and "nothing was done" in old.result().stopped


def test_search_is_one_fixed_link():
    from phone_agent.protocol import CommandError, parse_line
    c = parse_line('search 小红书 "hot pot 火锅"')
    assert c.op == "link" and c.text == "xhsdiscover://search/result?keyword=hot%20pot%20%E7%81%AB%E9%94%85"
    assert parse_line('search "app store" notes').text.endswith("term=notes")
    try:
        parse_line('search WeChat "x"')
        raise AssertionError("WeChat has no search link")
    except CommandError as exc:
        assert "rednote" in str(exc)
    try:
        parse_line('link "tel:123"')
        raise AssertionError("the model cannot send its own links")
    except CommandError:
        pass


def test_unnamed_cards_say_where_they_are():
    from phone_agent.protocol import compress, page_key
    s = Screen(platform="ios", app="rednote", width=400, height=900, elements=[
        Element(1, "Button", label="Search", rect=(0, 0, 400, 50)),
        Element(2, "Cell", rect=(0, 100, 200, 250)), Element(3, "Cell", rect=(200, 100, 200, 250)),
        Element(4, "Cell", rect=(0, 650, 200, 250))])
    text = compress(s)
    assert "#2 Cell (no name, top left)" in text and "#3 Cell (no name, top right)" in text
    assert "#4 Cell (no name, bottom left)" in text
    assert page_key(s) == "rednote|Search"
