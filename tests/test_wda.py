import json

import httpx
import pytest

from bridge_ios.wda import WDA
from phone_agent.protocol import Command

pytestmark = pytest.mark.asyncio

SOURCE = {"type": "Application", "rawIdentifier": "com.apple.Preferences", "label": "Settings", "rect": {"x": 0, "y": 0, "width": 390, "height": 844},
          "children": [{"type": "Window", "rect": {"x": 0, "y": 0, "width": 390, "height": 844}, "children": [
              {"type": "NavigationBar", "label": "Settings", "rect": {"x": 0, "y": 47, "width": 390, "height": 96}},
              {"type": "SearchField", "label": "Search", "placeholderValue": "Search", "rect": {"x": 16, "y": 150, "width": 358, "height": 36}},
              {"type": "Cell", "label": "Wi-Fi", "value": "Home", "rect": {"x": 16, "y": 300, "width": 358, "height": 44}},
              {"type": "Other", "rect": {"x": 0, "y": 0, "width": 1, "height": 1}},
              {"type": "Button", "label": "Hidden", "isVisible": "0", "rect": {"x": 0, "y": 0, "width": 9, "height": 9}}]}]}


def fake_wda(calls):
    def handler(req: httpx.Request) -> httpx.Response:
        calls.append((req.method, req.url.path, json.loads(req.content or b"null")))
        p = req.url.path
        if p == "/session":
            return httpx.Response(200, json={"value": {"sessionId": "S1"}, "sessionId": "S1"})
        if p.endswith("/window/size"):
            return httpx.Response(200, json={"value": {"width": 390, "height": 844}})
        if p == "/source":
            return httpx.Response(200, json={"value": SOURCE})
        return httpx.Response(200, json={"value": None})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://wda")


async def test_source_to_screen_and_tap():
    calls = []
    wda = WDA(client=fake_wda(calls))
    await wda.start()
    s = await wda.observe()
    assert s.app == "com.apple.Preferences"
    assert [(e.id, e.type, e.label) for e in s.elements] == [(1, "SearchField", "Search"), (2, "Cell", "Wi-Fi")]
    assert s.elements[1].value == "Home"
    res = await wda.act(s.snapshot_id, Command("tap", target=2))
    assert res.ok
    assert ("POST", "/session/S1/wda/tap", {"x": 195, "y": 322}) in calls
    res = await wda.act(s.snapshot_id, Command("type", target=1, text="wifi"))
    assert ("POST", "/session/S1/wda/keys", {"value": list("wifi")}) in calls
    assert (await wda.act(s.snapshot_id, Command("tap", target=9))).error == "no_target"
