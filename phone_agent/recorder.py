"""Trajectory recorder: saves each agent step of a task as training data.

A trajectory (an "episode") is one task from start to end: the goal, then for each step the screen the agent planned
on, a screenshot of it, the command, and the result. One episode is one folder:

    <TRAJECTORY_DIR>/<episode_id>/episode.json   and   000.jpg, 001.jpg, ...

The recorder wraps the device, so it sees every observe and act call and needs no change in the runner. It records
only between begin() and end(): normal voice sessions are not saved.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from .protocol import ActResult, Command, DeviceUnavailable, Screen

log = logging.getLogger("phone-agent")

# Text typed into these fields is never saved, and their step has no screenshot.
SECRET_TYPES = ("SecureTextField",)
STATUSES = ("success", "fail", "infra_error", "timeout", "stopped")


class Device(Protocol):
    async def observe(self) -> Screen: ...
    async def act(self, snapshot_id: str, command: Command) -> ActResult: ...
    async def screenshot(self) -> bytes: ...


def point_1000(screen: Screen | None, cmd: Command) -> list[int] | None:
    """The tap point of a tap or type command, scaled to 0..1000 on each axis, for models that use pixels only."""
    if screen is None or cmd.target is None or not screen.width or not screen.height:
        return None
    el = screen.by_id(cmd.target)
    if el is None:
        return None
    x, y = el.center
    return [round(x * 1000 / screen.width), round(y * 1000 / screen.height)]


class Recorder:
    def __init__(self, root: str | Path, device_info: dict[str, Any] | None = None,
                 agent_info: dict[str, Any] | None = None, screenshots: bool = True) -> None:
        self.root = Path(root)
        self.device_info = device_info or {}
        self.agent_info = agent_info or {}
        self.screenshots = screenshots
        self.episode: dict[str, Any] | None = None
        self.folder: Path | None = None
        self._t0 = 0.0
        self._batch = ""

    @property
    def active(self) -> bool:
        return self.episode is not None

    def begin(self, goal: str, task_id: str = "", source: str = "rollout") -> str:
        """Start a new episode. An episode that is still open ends first as 'stopped'."""
        if self.active:
            self.end("stopped", note="a new episode started")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        episode_id = f"{stamp}-{secrets.token_hex(3)}"
        self.folder = self.root / episode_id
        self.folder.mkdir(parents=True, exist_ok=False)
        self._t0 = time.monotonic()
        self.episode = {"episode_id": episode_id, "task_id": task_id, "goal": goal, "source": source,
                        "started_at": datetime.now(timezone.utc).isoformat(), "device": self.device_info,
                        "agent": self.agent_info, "steps": [], "agent_said": [], "end": None}
        self._save()
        log.info("episode %s started", episode_id)
        return episode_id

    def note_batch(self, commands: str) -> None:
        """The command lines that the model sent in one tool call. Each step keeps the batch it came from."""
        self._batch = commands

    def note_said(self, text: str) -> None:
        if self.active and text:
            self.episode["agent_said"].append({"t": self._now(), "text": text})

    def end(self, status: str, answer: str = "", note: str = "", judge: str = "agent") -> dict[str, Any] | None:
        """Close the episode. `judge` says who gave the status: 'agent' (self report) until a person or a model
        checks it. A self-reported success with a device failure in a step is saved as 'infra_error'."""
        if not self.active:
            return None
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}")
        steps = self.episode["steps"]
        if status != "success" and any((s["result"] or {}).get("error") == "device_error" for s in steps):
            status = "infra_error"
        self.episode["end"] = {"status": status, "answer": answer, "note": note, "judge": judge,
                               "seconds": self._now(), "steps": len(steps)}
        self._save()
        log.info("episode %s ended: %s, %d steps", self.episode["episode_id"], status, len(steps))
        done, self.episode, self.folder = self.episode, None, None
        return done

    async def step(self, device: Device, screen: Screen | None, cmd: Command, run) -> ActResult:
        """Record one act call: screenshot first (the state the action is on), then the action and its result."""
        if not self.active:
            return await run()
        steps = self.episode["steps"]
        n = len(steps)
        target = screen.by_id(cmd.target) if screen and cmd.target is not None else None
        secret = target is not None and target.type in SECRET_TYPES
        shot = None
        if self.screenshots and not secret:
            try:
                jpeg = await device.screenshot()
                shot = f"{n:03d}.jpg"
                (self.folder / shot).write_bytes(jpeg)
            except Exception as exc:  # noqa: BLE001 - a missing picture must not stop the task
                log.warning("step screenshot failed: %s", exc)
        action = cmd.to_dict()
        if secret and action.get("text"):
            action["text"] = "<secret>"
        t, start = self._now(), time.monotonic()
        try:
            result = await run()
        except DeviceUnavailable as exc:
            result = ActResult(False, "device_error", str(exc))
        steps.append({"t": t, "screenshot": shot, "screen": json.loads(screen.to_json()) if screen else None,
                      "batch": self._batch, "action": action, "point_1000": point_1000(screen, cmd),
                      "result": asdict(result), "ms": round((time.monotonic() - start) * 1000)})
        self._save()
        return result

    def _now(self) -> float:
        return round(time.monotonic() - self._t0, 3)

    def _save(self) -> None:
        tmp = self.folder / "episode.json.tmp"
        tmp.write_text(json.dumps(self.episode, ensure_ascii=False, indent=1))
        tmp.replace(self.folder / "episode.json")


class RecordingDevice:
    """A device that records each act call while an episode is open. It keeps the last screens it saw, so a step
    saves the screen that the command was planned on (its snapshot_id), not a later one."""

    def __init__(self, device: Device, recorder: Recorder, keep: int = 5) -> None:
        self.device, self.recorder, self.keep = device, recorder, keep
        self._seen: dict[str, Screen] = {}

    async def observe(self) -> Screen:
        screen = await self.device.observe()
        self._seen[screen.snapshot_id] = screen
        while len(self._seen) > self.keep:
            self._seen.pop(next(iter(self._seen)))
        return screen

    async def act(self, snapshot_id: str, command: Command) -> ActResult:
        screen = self._seen.get(snapshot_id)
        return await self.recorder.step(self.device, screen, command, lambda: self.device.act(snapshot_id, command))

    async def screenshot(self) -> bytes:
        return await self.device.screenshot()


def from_env(device: Device, agent_info: dict[str, Any]) -> tuple[Device, Recorder | None]:
    """Wrap the device in a recorder when TRAJECTORY_DIR is set. TRAJECTORY_SCREENSHOTS=0 turns pictures off."""
    root = os.environ.get("TRAJECTORY_DIR")
    if not root:
        return device, None
    rec = Recorder(root, agent_info=agent_info, screenshots=os.environ.get("TRAJECTORY_SCREENSHOTS", "1") != "0")
    return RecordingDevice(device, rec), rec
