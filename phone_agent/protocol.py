"""Device protocol v1. Shared by the agent worker and every device client (iOS bridge, Android app).

Transport: LiveKit. The worker calls two RPC methods on the device participant:
  device.observe  {}                                  -> Screen JSON
  device.act      {"v":1,"snapshot_id":..,"command":{..}} -> ActResult JSON
The device publishes events on the data topic "device.event":
  {"type":"screen_changed","snapshot_id":".."}   and   {"type":"user_touch"}
See PROTOCOL.md for the full description.
"""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from urllib.parse import quote
from dataclasses import asdict, dataclass, field
from typing import Any

VERSION = 1
RPC_OBSERVE = "device.observe"
RPC_ACT = "device.act"
EVENT_TOPIC = "device.event"
RPC_SCREENSHOT = "device.screenshot"  # the device answers by streaming a JPEG to the caller on SCREENSHOT_TOPIC
SCREENSHOT_TOPIC = "device.screenshot"


# At the start of a label, or of one part of it: an iPhone Storage row can read "iPhone, Sizing…".
LOADING_WORDS = re.compile(r"(?:^|[,\n]\s*)(loading|sizing|calculating|updating|searching)\b", re.I)


def is_loading(screen: "Screen") -> bool:
    """A spinner or a 'Sizing…' / 'Loading…' label: values on this screen are not final yet
    (iPhone Storage showed Available 70.2 GB while sizing, then 70.78 GB)."""
    return any(e.type == "ProgressIndicator" for e in screen.elements) or will_settle(screen)


def will_settle(screen: "Screen") -> bool:
    """True when waiting should help: a spinner that turns, or a loading word. A progress bar does not count:
    it can stay on screen for ever (a music player)."""
    return any((e.type == "ActivityIndicator" and e.value != "0" and "halted" not in e.label.lower())
               or (e.type not in OWN_TEXT and (LOADING_WORDS.search(e.label) or LOADING_WORDS.search(e.value)))
               for e in screen.elements)


# What the user typed, or a control's own name ("Updating" can be a title in a list): not a loading sign.
OWN_TEXT = ("TextField", "SearchField", "SecureTextField", "TextView", "Button", "Link", "Icon", "Image")


def needs_picture(screen: "Screen") -> bool:
    """True when the element list alone does not say what is on screen: many items have no name
    (WeChat article cards, chat bubbles, web pages, games). Then the model also gets a screenshot."""
    items = [e for e in screen.elements if e.type not in ("More", "Keyboard")]
    unnamed = [e for e in items if not (e.label or e.value or e.hint)]
    return len(items) < 3 or len(unnamed) >= 4 or len(unnamed) >= 0.3 * len(items)

OPS = ("tap", "type", "swipe", "back", "home", "open", "wait", "search")

# "search <app> <text>" opens the app's own search results with one link: one step, not open + tap + type.
# Only these fixed links: the model cannot send a URL of its own.
SEARCH_LINKS = {
    "rednote": "xhsdiscover://search/result?keyword={q}",
    "youtube": "youtube://results?search_query={q}",
    "maps": "maps://?q={q}",
    "google maps": "comgooglemaps://?q={q}",
    "google": "https://www.google.com/search?q={q}",
    "safari": "https://www.google.com/search?q={q}",
    "app store": "itms-apps://search.itunes.apple.com/WebObjects/MZSearch.woa/wa/search?media=software&term={q}",
    "spotify": "spotify:search:{q}",
}
SEARCH_NAMES = {"小红书": "rednote", "xiaohongshu": "rednote", "red": "rednote", "apple maps": "maps", "web": "google"}


def search_link(app: str, query: str) -> str:
    key = SEARCH_NAMES.get(app.lower(), app.lower())
    if key not in SEARCH_LINKS:
        raise CommandError(f"no search link for {app!r}: use open, then tap the search field and type, in one batch."
                           f" Search links exist for: {', '.join(SEARCH_LINKS)}")
    return SEARCH_LINKS[key].format(q=quote(query))
DIRECTIONS = ("up", "down", "left", "right")


@dataclass
class Element:
    id: int
    type: str
    label: str = ""
    value: str = ""
    hint: str = ""
    rect: tuple[int, int, int, int] = (0, 0, 0, 0)  # x, y, width, height in screen points
    enabled: bool = True
    actions: list[str] = field(default_factory=lambda: ["tap"])

    @property
    def center(self) -> tuple[int, int]:
        x, y, w, h = self.rect
        return x + w // 2, y + h // 2

    def key(self) -> tuple[str, str, tuple[int, int, int, int]]:
        """Identity of an element across two snapshots: same type, label and place."""
        return (self.type, self.label, tuple(self.rect))


@dataclass
class Screen:
    platform: str  # "ios" or "android"
    app: str
    width: int
    height: int
    elements: list[Element]
    snapshot_id: str = ""

    def __post_init__(self) -> None:
        if not self.snapshot_id:
            self.snapshot_id = snapshot_id_for(self.elements)

    def by_id(self, element_id: int) -> Element | None:
        return next((e for e in self.elements if e.id == element_id), None)

    def to_json(self) -> str:
        d = asdict(self)
        d["v"] = VERSION
        return json.dumps(d)

    @classmethod
    def from_json(cls, text: str) -> "Screen":
        d = json.loads(text)
        d.pop("v", None)
        d["elements"] = [Element(**{**e, "rect": tuple(e["rect"])}) for e in d["elements"]]
        return cls(**d)


def snapshot_id_for(elements: list[Element]) -> str:
    raw = "|".join(f"{e.type}:{e.label}:{e.value}:{e.rect}" for e in elements)
    return hashlib.sha1(raw.encode()).hexdigest()[:10]


def where(e: "Element", width: int, height: int) -> str:
    """Where an item is, in words, for items with no name: 'top left', 'middle right'."""
    if not width or not height:
        return ""
    x, y = e.center
    row = ("top", "middle", "bottom")[min(2, y * 3 // height)]
    col = ("left", "center", "right")[min(2, x * 3 // width)]
    return f"{row} {col}"


def page_key(screen: "Screen") -> str:
    """Same app page, even after a scroll: the app plus its first few names (top bar, tabs)."""
    names = [e.label for e in screen.elements if e.label][:3]
    return screen.app + "|" + "|".join(names)


def compress(screen: Screen, max_elements: int = 120) -> str:
    """The screen as short text lines for the model: '#12 Button "Request UberX" [tap]'."""
    lines = [f"screen {screen.snapshot_id} app={screen.app} {screen.width}x{screen.height}"]
    for e in screen.elements[:max_elements]:
        text = e.label or e.hint
        parts = [f"#{e.id}", e.type]
        if text:
            parts.append(json.dumps(text[:80], ensure_ascii=False))
        elif e.actions and not e.value:  # a card or picture with no name: say where it is
            parts.append(f"(no name, {where(e, screen.width, screen.height)})")
        if e.value and e.value != e.label:
            parts.append(f"value={json.dumps(e.value[:60], ensure_ascii=False)}")
        if not e.enabled:
            parts.append("disabled")
        parts.append("[" + ",".join(e.actions) + "]")
        lines.append(" ".join(parts))
    if is_loading(screen):
        lines.append("note: this screen is still loading, so its numbers may change. "
                     "Run 'wait 1500' and look again before you read values to the user.")
    if len(screen.elements) > max_elements:
        lines.append(f"... {len(screen.elements) - max_elements} more elements")
    return "\n".join(lines)


@dataclass
class Command:
    op: str
    target: int | None = None
    text: str | None = None
    direction: str | None = None
    app: str | None = None
    ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None}

    def __str__(self) -> str:
        bits = [self.op]
        if self.target is not None:
            bits.append(f"#{self.target}")
        for v in (self.text, self.direction, self.app, self.ms):
            if v is not None:
                bits.append(json.dumps(v) if isinstance(v, str) and " " in v else str(v))
        return " ".join(bits)


class CommandError(ValueError):
    pass


class DeviceUnavailable(RuntimeError):
    """The phone could not give its screen: the app on it is frozen, or the link is down."""


def parse_line(line: str) -> Command:
    """Parse one command line. Grammar:
    tap #N | type #N "text" | swipe up|down|left|right [#N] | back | home | open <app> | wait <ms>
    | search <app> "text"
    """
    try:
        words = shlex.split(line.strip())
    except ValueError as exc:
        raise CommandError(f"bad quotes in {line!r}") from exc
    if not words:
        raise CommandError("empty line")
    op, args = words[0].lower(), words[1:]
    target = lambda s: int(re.sub(r"^#", "", s))  # noqa: E731
    try:
        if op == "tap" and len(args) == 1:
            return Command("tap", target=target(args[0]))
        if op == "type" and len(args) >= 2:
            return Command("type", target=target(args[0]), text=" ".join(args[1:]))
        if op == "swipe" and len(args) == 1 and args[0].lower() in DIRECTIONS:
            return Command("swipe", direction=args[0].lower())
        if op == "swipe" and len(args) == 2 and args[0].lower() in DIRECTIONS:  # swipe on one row (e.g. delete)
            return Command("swipe", direction=args[0].lower(), target=target(args[1]))
        if op in ("back", "home") and not args:
            return Command(op)
        if op == "open" and args:  # "open App Store" has a space
            return Command("open", app=" ".join(args))
        if op == "search" and len(args) >= 2:  # search rednote "hot pot"  |  search "app store" "notes app"
            return Command("link", text=search_link(args[0], " ".join(args[1:])), app=args[0])
        if op == "wait" and len(args) == 1:
            return Command("wait", ms=min(int(args[0]), 5000))
    except CommandError:
        raise
    except ValueError as exc:
        raise CommandError(f"bad argument in {line!r}") from exc
    raise CommandError(f"unknown command {line!r}")


def parse_commands(text: str) -> list[Command]:
    return [parse_line(l) for l in text.splitlines() if l.strip() and not l.strip().startswith("//")]


@dataclass
class ActResult:
    ok: bool
    error: str | None = None  # stale_target | no_target | unsupported | device_error
    detail: str | None = None

    def to_json(self) -> str:
        return json.dumps({k: v for k, v in asdict(self).items() if v is not None})

    @classmethod
    def from_json(cls, text: str) -> "ActResult":
        return cls(**json.loads(text))


def resolve_target(cmd: Command, planned: Screen | None, current: Screen) -> Element | ActResult:
    """Find the element that the command meant, in the current screen.

    The model plans on snapshot `planned`. If the screen changed since then, the element must still be
    there with the same type, label and place; otherwise the device refuses with stale_target.
    """
    if cmd.target is None:
        return ActResult(False, "no_target", "command needs #N")
    if planned is None or planned.snapshot_id == current.snapshot_id:
        el = current.by_id(cmd.target)
        return el if el else ActResult(False, "no_target", f"#{cmd.target} not on screen")
    old = planned.by_id(cmd.target)
    if old is None:
        return ActResult(False, "no_target", f"#{cmd.target} not in snapshot {planned.snapshot_id}")
    match = next((e for e in current.elements if e.key() == old.key()), None)
    return match if match else ActResult(False, "stale_target", f"#{cmd.target} {old.label!r} moved or is gone")
