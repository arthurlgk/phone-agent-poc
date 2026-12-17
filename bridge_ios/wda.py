"""Drive an iPhone through WebDriverAgent (the Xcode UI test runner). Needs Developer Mode on the phone.

WebDriverAgent listens on port 8100 on the phone. Reach it over USB with `iproxy 8100 8100`, or over Wi-Fi with the
phone's IP address. Routes used here come from appium/WebDriverAgent (FBElementCommands.m, FBDebugCommands.m,
FBSessionCommands.m, FBCustomCommands.m).
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from phone_agent.protocol import ActResult, Command, Element, Screen, resolve_target

# Element types that a user can act on. Others (static text, images) are kept only when they carry a label.
ACTIONABLE = {
    "Button": ["tap"], "Cell": ["tap"], "Link": ["tap"], "Switch": ["tap"], "Tab": ["tap"], "Icon": ["tap"],
    "MenuItem": ["tap"], "SegmentedControl": ["tap"], "Slider": ["swipe"], "Image": ["tap"],
    "TextField": ["tap", "type"], "SecureTextField": ["tap", "type"], "SearchField": ["tap", "type"],
    "TextView": ["tap", "type"], "Key": ["tap"],
}
SKIP = {"Application", "Window", "Other", "Group", "ScrollView", "Table", "CollectionView", "NavigationBar",
        "TabBar", "Toolbar", "Keyboard", "StatusBar"}


def flatten(node: dict[str, Any], out: list[Element], app: list[str], size: tuple[int, int] = (0, 0)) -> None:
    kind = node.get("type", "")
    if kind == "Application" and not app:
        app.append(node.get("rawIdentifier") or node.get("name") or node.get("label") or "")
    visible = node.get("isVisible", node.get("visible", "1")) not in ("0", False, 0)
    label = node.get("label") or node.get("name") or ""
    value = node.get("value") or ""
    rect = node.get("rect") or {}
    r = (int(rect.get("x", 0)), int(rect.get("y", 0)), int(rect.get("width", 0)), int(rect.get("height", 0)))
    # WDA's own "visible" check is slow, so we skip it in the query and keep elements whose center is on screen.
    cx, cy = r[0] + r[2] // 2, r[1] + r[3] // 2
    on_screen = not size[0] or (0 <= cx < size[0] and 0 <= cy < size[1])
    keep = visible and on_screen and r[2] > 0 and r[3] > 0 and kind not in SKIP and (kind in ACTIONABLE or label or value)
    if keep:
        enabled = node.get("isEnabled", node.get("enabled", "1")) not in ("0", False, 0)
        out.append(Element(
            id=len(out) + 1, type=kind, label=str(label), value=str(value) if value != label else "",
            hint=str(node.get("placeholderValue") or ""), rect=r, enabled=enabled,
            actions=ACTIONABLE.get(kind, ["tap"]),
        ))
    for child in node.get("children") or []:
        flatten(child, out, app, size)


def screen_from_source(source: dict[str, Any], width: int, height: int) -> Screen:
    elements: list[Element] = []
    app: list[str] = []
    flatten(source, elements, app, (width, height))
    return Screen(platform="ios", app=app[0] if app else "", width=width, height=height, elements=elements)


class WDA:
    def __init__(self, base_url: str = "http://127.0.0.1:8100", client: httpx.AsyncClient | None = None) -> None:
        self.http = client or httpx.AsyncClient(base_url=base_url, timeout=20)
        self.session: str | None = None
        self.size = (0, 0)
        self.last: dict[str, Screen] = {}  # recent snapshots, so a command can name the screen it planned on
        self._inflight: asyncio.Task[Screen] | None = None  # WDA serves one tree read at a time: share it

    async def _call(self, method: str, path: str, body: dict | None = None) -> Any:
        r = await self.http.request(method, path, json=body)
        data = r.json()
        if r.status_code >= 400 or (isinstance(data.get("value"), dict) and "error" in data["value"]):
            raise RuntimeError(f"WDA {method} {path}: {data.get('value')}")
        return data.get("value")

    async def start(self) -> None:
        await self._call("GET", "/status")
        r = await self.http.post("/session", json={"capabilities": {"alwaysMatch": {}}})
        self.session = r.json().get("sessionId") or r.json()["value"]["sessionId"]
        size = await self._call("GET", f"/session/{self.session}/window/size")
        self.size = (int(size["width"]), int(size["height"]))

    def _s(self, path: str) -> str:
        return f"/session/{self.session}{path}"

    async def observe(self) -> Screen:
        """Read the screen. Calls that arrive while a read is running share that read, so the bridge's
        background poll and the worker's RPC do not queue behind each other on WDA."""
        if self._inflight is None or self._inflight.done():
            self._inflight = asyncio.ensure_future(self._read())
        return await asyncio.shield(self._inflight)

    async def _read(self) -> Screen:
        source = await self._call("GET", "/source?format=json&excluded_attributes=visible,accessible")
        screen = screen_from_source(source, *self.size)
        self.last[screen.snapshot_id] = screen
        if len(self.last) > 5:
            self.last.pop(next(iter(self.last)))
        return screen

    async def act(self, snapshot_id: str, cmd: Command) -> ActResult:
        try:
            if cmd.op in ("tap", "type"):
                current = await self.observe()
                el = resolve_target(cmd, self.last.get(snapshot_id), current)
                if isinstance(el, ActResult):
                    return el
                x, y = el.center
                await self._call("POST", self._s("/wda/tap"), {"x": x, "y": y})
                if cmd.op == "type":
                    await asyncio.sleep(0.3)
                    await self._call("POST", self._s("/wda/keys"), {"value": list(cmd.text or "")})
            elif cmd.op == "swipe":
                w, h = self.size
                cx, cy = w // 2, h // 2
                d = {"up": (cx, int(h * .75), cx, int(h * .25)), "down": (cx, int(h * .25), cx, int(h * .75)),
                     "left": (int(w * .85), cy, int(w * .15), cy), "right": (int(w * .15), cy, int(w * .85), cy)}
                fx, fy, tx, ty = d[cmd.direction or "up"]
                await self._call("POST", self._s("/wda/dragfromtoforduration"),
                                 {"fromX": fx, "fromY": fy, "toX": tx, "toY": ty, "duration": 0.1})
            elif cmd.op == "back":  # iOS has no back key: swipe in from the left edge
                w, h = self.size
                await self._call("POST", self._s("/wda/dragfromtoforduration"),
                                 {"fromX": 2, "fromY": h // 2, "toX": int(w * .7), "toY": h // 2, "duration": 0.1})
            elif cmd.op == "home":
                await self._call("POST", "/wda/homescreen")
            elif cmd.op == "open":
                await self._call("POST", self._s("/wda/apps/launch"), {"bundleId": cmd.app})
            else:
                return ActResult(False, "unsupported", cmd.op)
        except RuntimeError as exc:
            return ActResult(False, "device_error", str(exc)[:300])
        return ActResult(True)
