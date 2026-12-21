"""Drive an iPhone through WebDriverAgent (the Xcode UI test runner). Needs Developer Mode on the phone.

WebDriverAgent listens on port 8100 on the phone. Reach it over USB with `iproxy 8100 8100`, or over Wi-Fi with the
phone's IP address. Routes used here come from appium/WebDriverAgent (FBElementCommands.m, FBDebugCommands.m,
FBSessionCommands.m, FBCustomCommands.m).
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import time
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
SPINNERS = {"ActivityIndicator"}  # kept without a label too: it says that the page still loads
SKIP = {"Application", "Window", "Other", "Group", "ScrollView", "Table", "CollectionView", "NavigationBar",
        "TabBar", "Toolbar", "Keyboard", "StatusBar"}


# Common iOS apps, so the model can say "open Settings" instead of a bundle id.
APP_IDS = {
    "settings": "com.apple.Preferences", "notes": "com.apple.mobilenotes", "safari": "com.apple.mobilesafari",
    "messages": "com.apple.MobileSMS", "mail": "com.apple.mobilemail", "maps": "com.apple.Maps",
    "photos": "com.apple.mobileslideshow", "camera": "com.apple.camera", "clock": "com.apple.mobiletimer",
    "calendar": "com.apple.mobilecal", "reminders": "com.apple.reminders", "phone": "com.apple.mobilephone",
    "contacts": "com.apple.MobileAddressBook", "app store": "com.apple.AppStore", "music": "com.apple.Music",
    "weather": "com.apple.weather", "calculator": "com.apple.calculator", "files": "com.apple.DocumentsApp",
    "wallet": "com.apple.Passbook", "health": "com.apple.Health", "facetime": "com.apple.facetime",
    "uber": "com.ubercab.UberClient", "whatsapp": "net.whatsapp.WhatsApp", "airbnb": "com.airbnb.app",
}

# Links that call, text or mail someone: never from the agent.
BLOCKED_SCHEMES = {"tel", "telprompt", "sms", "facetime", "facetime-audio", "mailto"}

# Apps that "open" restarts, so they show their top screen and not the page the user left them on.
FRESH_START = {"com.apple.Preferences"}

# A row (Cell) or control that has its own label speaks for its children: their text is already in its label.
OWNERS = {"Button", "Cell", "Link", "Switch", "Tab", "Icon", "MenuItem", "TextField", "SecureTextField",
          "SearchField", "TextView"}


def _text(node: dict[str, Any]) -> str:
    return str(node.get("label") or node.get("name") or "")


def _decorative_image(label: str) -> bool:
    # No label, an SF Symbol name ("chevron.forward"), or an asset name ("mealType3140Colorful").
    return not label or ("." in label and " " not in label) or (" " not in label and any(c.isdigit() for c in label))


def flatten(node: dict[str, Any], out: list[Element], app: list[str], size: tuple[int, int] = (0, 0),
            below: list[int] | None = None, owner: str | None = None) -> None:
    """Walk the WDA tree and keep one line per thing a person would see or touch.

    owner is the label of the nearest kept row/control above this node. Children whose text is part of that
    label (the row's title, its chevron and icon) are dropped, so one Settings row is one line, not five."""
    kind = node.get("type", "")
    if kind == "Application" and not app:
        app.append(node.get("rawIdentifier") or _text(node))
    visible = node.get("isVisible", node.get("visible", "1")) not in ("0", False, 0)
    label = _text(node)
    value = node.get("value") or ""
    rect = node.get("rect") or {}
    r = (int(rect.get("x", 0)), int(rect.get("y", 0)), int(rect.get("width", 0)), int(rect.get("height", 0)))
    # WDA's own "visible" check is slow, so we skip it in the query and keep elements whose center is on screen.
    cx, cy = r[0] + r[2] // 2, r[1] + r[3] // 2
    on_screen = not size[0] or (0 <= cx < size[0] and 0 <= cy < size[1])
    keep = visible and r[2] > 0 and r[3] > 0 and kind not in SKIP and (kind in ACTIONABLE or kind in SPINNERS or label or value)
    if keep and kind == "Image" and _decorative_image(label):
        keep = False
    if keep and kind == "Cell" and not label:
        keep = False  # an unlabeled row: its labeled children speak for it
    if keep and owner is not None and kind not in ("TextField", "SecureTextField", "SearchField", "TextView"):
        if not label or label in owner or (kind == "Switch" and not label):
            keep = False  # repeats the row/control above it
    if keep and kind == "Switch" and not label:
        keep = False
    if keep and not on_screen:
        if below is not None and size[1] and cy >= size[1]:
            below.append(1)
        keep = False
    child_owner = owner
    if keep:
        enabled = node.get("isEnabled", node.get("enabled", "1")) not in ("0", False, 0)
        out.append(Element(
            id=len(out) + 1, type=kind, label=label, value=str(value) if value != label else "",
            hint=str(node.get("placeholderValue") or ""), rect=r, enabled=enabled,
            actions=[] if kind in SPINNERS else ACTIONABLE.get(kind, ["tap"]),
        ))
        if kind in OWNERS and label:
            child_owner = label
    for child in node.get("children") or []:
        flatten(child, out, app, size, below, child_owner)


def screen_from_source(source: dict[str, Any], width: int, height: int) -> Screen:
    elements: list[Element] = []
    app: list[str] = []
    below: list[int] = []
    flatten(source, elements, app, (width, height), below)
    keys = [e for e in elements if e.type == "Key"]
    if len(keys) > 5:  # the keyboard: one line, not 30 keys. Use type #N on the field instead.
        elements = [e for e in elements if e.type != "Key"]
        elements.append(Element(id=0, type="Keyboard", label="keyboard is open", rect=keys[0].rect, actions=[]))
    if below:
        elements.append(Element(id=0, type="More", label="more items below: swipe up to see them",
                                rect=(0, height - 1, 1, 1), actions=[]))
    for i, e in enumerate(elements, 1):
        e.id = i
    return Screen(platform="ios", app=(app[0] if app else "") or "Home Screen", width=width, height=height, elements=elements)


class WDA:
    def __init__(self, base_url: str = "http://127.0.0.1:8100", client: httpx.AsyncClient | None = None) -> None:
        self.http = client or httpx.AsyncClient(base_url=base_url, timeout=20)
        self.session: str | None = None
        self.size = (0, 0)
        self.last: dict[str, Screen] = {}  # recent snapshots, so a command can name the screen it planned on
        self._inflight: asyncio.Task[Screen] | None = None  # WDA serves one tree read at a time: share it
        self._acted = False  # an action ran since the last read: the next read must start after it and settle
        self._acted_op = ""  # the last action's op: a scroll keeps moving after the finger lifts
        self._before = ""  # snapshot id before the last action, to see if the screen changed yet
        self._fresh: tuple[str, float] | None = None  # (snapshot id, time) of the newest read
        self.settle_s = int(os.environ.get("WDA_SETTLE_MS", "350")) / 1000

    async def _call(self, method: str, path: str, body: dict | None = None) -> Any:
        r = await self.http.request(method, path, json=body)
        data = r.json()
        if r.status_code >= 400 or (isinstance(data.get("value"), dict) and "error" in data["value"]):
            raise RuntimeError(f"WDA {method} {path}: {data.get('value')}")
        return data.get("value")

    async def start(self) -> None:
        await self._call("GET", "/status")
        await self._new_session()

    async def _new_session(self) -> None:
        r = await self.http.post("/session", json={"capabilities": {"alwaysMatch": {}}})
        self.session = r.json().get("sessionId") or r.json()["value"]["sessionId"]
        # No waiting for "idle": a moving app is never idle, and _settled_read waits for the screen itself. The
        # deadline frees WDA when the app on screen is frozen; without it one read blocks for ever.
        await self._call("POST", self._s("/appium/settings"), {"settings": {
            "waitForIdleTimeout": 0, "animationCoolOffTimeout": 0, "accessibilityDeadline": 5}})
        size = await self._call("GET", f"/session/{self.session}/window/size")
        self.size = (int(size["width"]), int(size["height"]))

    def _s(self, path: str) -> str:
        return f"/session/{self.session}{path}"

    async def observe(self) -> Screen:
        """Read the screen. Calls that arrive while a read is running share that read, so the bridge's
        background poll and the worker's RPC do not queue behind each other on WDA."""
        if self._inflight is None or self._inflight.done():
            self._inflight = asyncio.ensure_future(self._settled_read() if self._acted else self._read())
            self._acted = False
        return await asyncio.shield(self._inflight)

    async def _settled_read(self, tries: int = 3) -> Screen:
        """After an action the screen animates (a push takes about 0.35 s). Wait that long, then read once.
        Read again only if the screen has not changed yet (the app was slow), or after a scroll, which keeps
        gliding: then read until two reads agree. Each read costs 0.3 to 1 s, so fewer reads = faster steps."""
        await asyncio.sleep(self.settle_s * (3 if self._acted_op == "link" else 1))
        screen = await self._read()
        scrolled = self._acted_op == "swipe"
        for _ in range(tries - 1):
            if not scrolled and screen.snapshot_id != self._before:
                return screen
            await asyncio.sleep(0.25)
            again = await self._read()
            if scrolled and again.snapshot_id == screen.snapshot_id:
                return again
            screen = again
        return screen

    async def _read(self) -> Screen:
        source = await self._call("GET", "/source?format=json&excluded_attributes=visible,accessible")
        screen = screen_from_source(source, *self.size)
        self.last[screen.snapshot_id] = screen
        if len(self.last) > 5:
            self.last.pop(next(iter(self.last)))
        self._fresh = (screen.snapshot_id, time.monotonic())
        return screen

    def _is_fresh(self, snapshot_id: str, max_age: float = 3.0) -> bool:
        """True if snapshot_id is the newest read, nothing acted since, and it is recent."""
        return (self._fresh is not None and self._fresh[0] == snapshot_id and not self._acted
                and time.monotonic() - self._fresh[1] < max_age)

    async def screenshot_jpeg(self, quality: int = 70) -> bytes:
        """The screen as a JPEG at point size (402x874 on an iPhone 16 Pro), about 50-100 KB."""
        from PIL import Image

        png = base64.b64decode(await self._call("GET", "/screenshot"))
        img = Image.open(io.BytesIO(png)).convert("RGB")
        if self.size[0]:
            img = img.resize(self.size)
        out = io.BytesIO()
        img.save(out, "JPEG", quality=quality)
        return out.getvalue()

    async def act(self, snapshot_id: str, cmd: Command) -> ActResult:
        self._before = self._fresh[0] if self._fresh else ""
        result = await self._act(snapshot_id, cmd)
        if not result.ok and result.error == "device_error" and "session" in (result.detail or "").lower():
            await self._new_session()  # another client (or a WDA restart) replaced our session: retry once
            result = await self._act(snapshot_id, cmd)
        self._acted, self._acted_op, self._inflight = True, cmd.op, None
        return result

    async def _act(self, snapshot_id: str, cmd: Command) -> ActResult:
        try:
            if cmd.op in ("tap", "type"):
                # The screen the command was planned on is usually the one we just read: tap it at once.
                # Read again only if something may have moved since (saves one read, 0.3 to 1 s, per tap).
                current = self.last[snapshot_id] if self._is_fresh(snapshot_id) else await self.observe()
                el = resolve_target(cmd, self.last.get(snapshot_id), current)
                if isinstance(el, ActResult):
                    return el
                x, y = el.center
                await self._call("POST", self._s("/wda/tap"), {"x": x, "y": y})
                if cmd.op == "type":
                    await asyncio.sleep(0.3)
                    # type replaces the field's text (it used to append: "General" + "Wi-Fi" = "GeneralWi-Fi").
                    old = el.value if el.value and el.value not in (el.hint, el.label) else ""
                    await self._call("POST", self._s("/wda/keys"), {"value": ["\b"] * len(old) + list(cmd.text or "")})
            elif cmd.op == "swipe":
                w, h = self.size
                if cmd.target is not None:  # swipe inside one element, e.g. a list row to show Delete
                    current = await self.observe()
                    el = resolve_target(Command("tap", target=cmd.target), self.last.get(snapshot_id), current)
                    if isinstance(el, ActResult):
                        return el
                    x, y, ew, eh = el.rect
                    cx, cy = x + ew // 2, y + eh // 2
                    d = {"left": (x + int(ew * .85), cy, x + int(ew * .15), cy),
                         "right": (x + int(ew * .15), cy, x + int(ew * .85), cy),
                         "up": (cx, y + int(eh * .85), cx, y + int(eh * .15)),
                         "down": (cx, y + int(eh * .15), cx, y + int(eh * .85))}
                else:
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
                # The call returns at once, but WDA reports the old app for about 1 s more.
                for _ in range(20):
                    if (await self._call("GET", "/wda/activeAppInfo"))["bundleId"] == "com.apple.springboard":
                        break
                    await asyncio.sleep(0.1)
            elif cmd.op == "open":
                app = cmd.app or ""
                bundle = APP_IDS.get(app.lower(), app)
                if bundle in FRESH_START:  # Settings reopens on the last deep page; start it at its top screen
                    await self._call("POST", self._s("/wda/apps/terminate"), {"bundleId": bundle})
                await self._call("POST", self._s("/wda/apps/launch"),
                                 {"bundleId": bundle, "shouldWaitForQuiescence": False})
            elif cmd.op == "link" and cmd.text and not cmd.text.split(":")[0].lower() in BLOCKED_SCHEMES:
                await self._call("POST", self._s("/url"), {"url": cmd.text})
            else:
                return ActResult(False, "unsupported", cmd.op)
        except RuntimeError as exc:
            return ActResult(False, "device_error", str(exc)[:300])
        return ActResult(True)
