"""The Swift device code in ios/app/Device must give the same result as bridge_ios/wda.py. Mac with Xcode only.

Extra trees to compare: SOURCES="a.json:b.json" (files with the "value" of WDA's /source?format=json)."""

import asyncio
import base64
import io
import json
import os
import pathlib
import shutil
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from PIL import Image

from bridge_ios.wda import WDA, screen_from_source
from phone_agent.protocol import Command, Screen

pytestmark = [pytest.mark.asyncio, pytest.mark.skipif(not shutil.which("swiftc"), reason="needs swiftc")]
APP = pathlib.Path(__file__).parent.parent / "ios" / "app"
W, H = 402, 874


def node(kind, label="", x=16, y=100, w=370, h=44, children=(), **more):
    return {"type": kind, "label": label, "rect": {"x": x, "y": y, "width": w, "height": h}, "children": list(children), **more}


TREE = node("Application", "Settings", 0, 0, W, H, rawIdentifier="com.apple.Preferences", children=[
    node("SearchField", "Search", y=60, placeholderValue="Search", value="Search"),
    node("SearchField", "Find", y=62, value="old “text” 日本"),
    node("Cell", "Wi-Fi, Home", y=110, children=[node("StaticText", "Wi-Fi", y=110), node("Image", "chevron.forward", y=110),
                                                 node("Switch", "", y=110, value="1"), node("StaticText", "New", y=110)]),
    node("Cell", "", y=160, children=[node("StaticText", "Plain", y=160.6, h=20.4)]),
    node("Switch", "Airplane Mode", y=210, value="0", isEnabled="0"),
    node("Image", "mealType3140Colorful", y=260), node("Image", "A photo of a dog", y=260),
    node("ActivityIndicator", "", y=300, w=20, h=20), node("ActivityIndicator", "In progress", y=330, value="1"),
    node("Button", "Hidden", y=350, isVisible="0"), node("Button", "", y=380), node("Button", "Left", x=-500, y=-41, w=33, h=33),
    node("Link", "a/b", y=400, name="n", value=3), node("Other", "skip me", y=420), node("Cell", "Far down", y=2000)])
_png = io.BytesIO()
Image.new("RGB", (W * 3, H * 3), "teal").save(_png, "PNG")
PNG = base64.b64encode(_png.getvalue()).decode()
KEYS = node("Application", "", 0, 0, W, H, children=[node("Key", c, 10 * i, 700, 9, 40) for i, c in enumerate("qwertyui")])


@pytest.fixture(scope="module")
def tool(tmp_path_factory):
    out = tmp_path_factory.mktemp("swift") / "devicecheck"
    subprocess.run(["swiftc", "-swift-version", "5", *map(str, sorted((APP / "Device").glob("*.swift"))),
                    str(APP / "DeviceCheck" / "main.swift"), "-o", str(out)], check=True, capture_output=True)
    return out


def ask(tool, *requests):
    text = "\n".join(json.dumps(r) for r in requests) + "\n"
    done = subprocess.run([tool], input=text, capture_output=True, text=True, check=True, timeout=60)
    return [json.loads(l) for l in done.stdout.splitlines()]


async def test_same_screen_from_the_same_tree(tool):
    trees = [TREE, KEYS] + [json.loads(pathlib.Path(p).read_text()) for p in os.environ.get("SOURCES", "").split(":") if p]
    for tree in trees:
        tree = tree.get("value", tree) if "children" not in tree else tree
        want = screen_from_source(tree, W, H)
        got = Screen.from_json(json.dumps(ask(tool, {"source": tree, "width": W, "height": H})[0]))
        assert [vars(e) for e in got.elements] == [vars(e) for e in want.elements][:len(got.elements)]
        assert (got.app, got.snapshot_id) == (want.app, want.snapshot_id)
        assert len(got.elements) == len(want.elements) or len(want.elements) > 90


class FakeRunner(BaseHTTPRequestHandler):
    calls: list = []

    def _send(self, value, code=200, **more):
        body = json.dumps({"value": value, **more}).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self._send({"width": W, "height": H} if self.path.endswith("/window/size") else
                   {"ready": True} if self.path == "/status" else
                   {"bundleId": "com.apple.springboard"} if self.path == "/wda/activeAppInfo" else PNG if self.path == "/screenshot" else TREE)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"null")
        if self.path == "/session":
            return self._send({"sessionId": "S1"}, sessionId="S1")
        self.calls.append((self.path, body))
        if self.path.endswith("launch") and body["bundleId"] == "no.such.app":
            return self._send({"error": "unknown", "message": "not installed"}, 500)
        self._send(None)

    def log_message(self, *a):
        pass


async def test_same_calls_for_the_same_commands(tool):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeRunner)
    Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    sid = screen_from_source(TREE, W, H).snapshot_id
    cmds = [Command("tap", 3), Command("tap", 99), Command("type", 2, text="new 日"), Command("type", 1, text="x"),
            *[Command("swipe", direction=d) for d in ("up", "down", "left", "right")],
            *[Command("swipe", 3, direction=d) for d in ("up", "down", "left", "right")],
            Command("back"), Command("home"), Command("open", app="Settings"), Command("open", app="App Store"),
            Command("open", app="no.such.app"), Command("link", text="xhsdiscover://search/result?keyword=a%20b"),
            Command("link", text="tel:123"), Command("fly")]

    async def python():
        wda = WDA(base)
        wda.settle_s = 0.01
        await wda.start()
        await wda.observe()
        return [await wda.act(sid, c) for c in cmds]

    FakeRunner.calls = []
    want = await python()
    want_calls, FakeRunner.calls = FakeRunner.calls, []
    got = await asyncio.to_thread(ask, tool, {"base": base}, {"observe": True},
                                  *[{"snapshot_id": sid, "command": c.to_dict()} for c in cmds])
    srv.shutdown()
    assert FakeRunner.calls == want_calls
    assert [(r["ok"], r.get("error")) for r in got[2:]] == [(r.ok, r.error) for r in want]


async def test_app_names_from_the_phone(tool):
    apps = {"WeChat": "com.tencent.xin", "Instagram": "com.burbn.instagram", "Microsoft Teams": "com.microsoft.teams",
            "YouTube": "com.google.ios.youtube", "YouTube Music": "com.google.ios.youtubemusic", "X": "com.atebits.Tweetie2",
            "rednote": "com.xingin.discover", "Google Maps": "com.google.Maps"}
    want = {"wechat": "com.tencent.xin", "We Chat": "com.tencent.xin", "insta": "com.burbn.instagram",
            "Teams": "com.microsoft.teams", "YouTube": "com.google.ios.youtube", "x": "com.atebits.Tweetie2",
            "小红书": "com.xingin.discover", "red notes": "com.xingin.discover", "微信": "com.tencent.xin",
            "抖音": [], "com.foo.bar": "com.foo.bar", "Settings": "com.apple.Preferences",
            "Maps": "com.apple.Maps", "Wechet": ["WeChat"], "Banking": []}
    got = ask(tool, {"apps": apps, "find": list(want)})[0]
    assert got == want
    assert ask(tool, {"apps": {}, "find": ["Foo"]})[0] == {"Foo": "Foo"}
