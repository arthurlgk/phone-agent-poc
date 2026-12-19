"""Runs the model's command lines on a device, one line at a time, and stops at once on barge-in or touch."""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from typing import Protocol

from .protocol import ActResult, Command, CommandError, DeviceUnavailable, Screen, compress, parse_line, will_settle

# A tap on an element whose words match this pattern needs a spoken "yes" first.
RISKY = re.compile(
    r"\b(pay|buy|purchase|checkout|place order|order now|send|delete|remove|transfer|book|confirm|request \w+|submit)\b",
    re.I,
)


class Device(Protocol):
    async def observe(self) -> Screen: ...
    async def act(self, snapshot_id: str, command: Command) -> ActResult: ...


@dataclass
class RunReport:
    done: list[str] = field(default_factory=list)
    stopped: str | None = None  # why the run stopped early
    screen: Screen | None = None

    def for_model(self) -> str:
        lines = [f"done: {d}" for d in self.done]
        if self.stopped:
            lines.append(f"stopped: {self.stopped}")
        if self.screen:
            lines.append(compress(self.screen))
        return "\n".join(lines)


class Runner:
    """Holds the latest screen and runs command lines against it."""

    def __init__(self, device: Device, load_wait_s: float = 8.0, load_poll_s: float = 0.7) -> None:
        self.device = device
        self.load_wait_s, self.load_poll_s = load_wait_s, load_poll_s
        self.screen: Screen | None = None
        self._cancel = asyncio.Event()
        self._cancel_reason = ""
        self._turn = 0  # goes up at each cancel: a run that waited in the queue through a cancel is out of date
        self._lock = asyncio.Lock()
        # The realtime model sometimes sends the same call twice at once. Running it twice taps twice.
        self._recent: dict[tuple[str, bool, str], tuple[float, asyncio.Future[RunReport]]] = {}

    def cancel(self, reason: str = "user spoke") -> None:
        """Barge-in or user touch: drop every queued command. The command in flight finishes."""
        self._cancel_reason = reason
        self._turn += 1
        self._cancel.set()

    async def observe(self) -> Screen:
        self.screen = await self.device.observe()
        return self.screen

    async def observe_loaded(self) -> Screen:
        """Read the screen. While it still loads (a spinner, "Sizing"), wait and read again, so the model
        never answers from half a page. Stops after load_wait_s, or at once when the user speaks."""
        screen = await self.observe()
        end = time.monotonic() + self.load_wait_s
        while will_settle(screen) and time.monotonic() < end and not self._cancel.is_set():
            try:
                await asyncio.wait_for(self._cancel.wait(), self.load_poll_s)
            except asyncio.TimeoutError:
                screen = await self.observe()
        return screen

    async def run(self, text: str, confirmed: bool = False) -> RunReport:
        """Run command lines. An identical call that arrives while the first runs, or up to 1 s after it,
        gets the first call's report instead of running again. Scrolls and back may repeat on purpose,
        so for them only the in-flight case counts."""
        # Same text on another screen is a new command ("tap #7" in Settings, then "tap #7" in General).
        key = (text.strip(), confirmed, self.screen.snapshot_id if self.screen else "")
        now = time.monotonic()
        prev = self._recent.get(key)
        repeatable = bool(re.search(r"^\s*(swipe|back|wait)\b", text, re.M))
        if prev and (not prev[1].done() or (not repeatable and now - prev[0] < 1.0)):
            return await asyncio.shield(prev[1])
        fut: asyncio.Future[RunReport] = asyncio.ensure_future(self._run(text, confirmed, self._turn))
        self._recent = {k: v for k, v in self._recent.items() if now - v[0] < 10} | {key: (now, fut)}
        report = await asyncio.shield(fut)
        self._recent[key] = (time.monotonic(), fut)  # the 1 s window counts from the end
        return report

    async def _run(self, text: str, confirmed: bool, turn: int) -> RunReport:
        async with self._lock:
            report = RunReport()
            if turn != self._turn:
                report.stopped = f"{self._cancel_reason} before this started; nothing was done"
                report.screen = self.screen
                return report
            self._cancel.clear()
            try:
                return await self._run_lines(text, confirmed, report)
            except DeviceUnavailable as exc:
                self.screen = None
                report.stopped = (f"the phone did not show its screen ({exc}). The app on it may be busy or frozen. "
                                  "Run 'wait 2000' once. If it fails again, run 'home' and tell the user")
                return report

    async def _run_lines(self, text: str, confirmed: bool, report: RunReport) -> RunReport:
        # Only tap and type need a screen to plan on. "open Settings" must not wait for a screen read
        # first (a home screen read can take 6 s).
        planned = self.screen
        lines = [l for l in text.splitlines() if l.strip()]
        for i, line in enumerate(lines):
            if self._cancel.is_set():
                report.stopped = f"{self._cancel_reason}; skipped {len(lines) - i} command(s)"
                break
            try:
                cmd = parse_line(line)
            except CommandError as exc:
                report.stopped = str(exc)
                break
            if cmd.op == "wait":
                await asyncio.sleep((cmd.ms or 0) / 1000)
                report.done.append(str(cmd))
                continue
            if cmd.op in ("tap", "type") and planned is None:
                planned = await self.observe()
            if cmd.op == "tap" and not confirmed:
                el = planned.by_id(cmd.target) if cmd.target is not None else None
                if el and RISKY.search(f"{el.label} {el.value}"):
                    report.stopped = (
                        f"needs_confirmation: '{el.label}' is a risky step. Ask the user; "
                        "call again with confirmed=true only after a clear yes"
                    )
                    break
            result = await self.device.act(planned.snapshot_id if planned else "", cmd)
            if not result.ok:
                report.stopped = f"{cmd}: {result.error} ({result.detail or ''})"
                break
            report.done.append(str(cmd))
            # The next line plans on the screen that this command produced.
            if i < len(lines) - 1 and cmd.op != "type":
                planned = await self.observe()
            elif cmd.op not in ("tap", "type"):
                planned = None  # the screen changed; read it again only if a later line needs it
        report.screen = await self.observe_loaded()
        return report
