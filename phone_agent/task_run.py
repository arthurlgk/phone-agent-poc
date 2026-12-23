"""Text task mode: the agent runs a list of tasks one after the other, and the recorder saves each as an episode.

The user starts it by voice ("start the data run"). The voice stays on, so the user can say stop at any time.
A touch on the screen stops the whole run.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Awaitable, Callable

from .recorder import Recorder

log = logging.getLogger("phone-agent")

DEFAULT_TASKS = Path(__file__).with_name("data_tasks.json")

TASK_PROMPT = ("Data run, task {n} of {total}: {goal}\n"
               "Do the task on the phone now, without questions to the user unless a step needs a yes. "
               "When it is done, or you cannot do it, call finish_task with success or fail and a short answer.")


def load_tasks(path: str | Path = DEFAULT_TASKS) -> list[dict]:
    tasks = json.loads(Path(path).read_text())["tasks"]
    return [t for t in tasks if t.get("goal")]


class TaskRun:
    """One data run. `ask` gives the model one task as an instruction; `reset` puts the phone on the Home Screen."""

    def __init__(self, recorder: Recorder, tasks: list[dict], ask: Callable[[str], Awaitable[None]],
                 reset: Callable[[], Awaitable[None]], cancel: Callable[[str], None],
                 timeout_s: float = 240.0) -> None:
        self.recorder, self.tasks, self.ask, self.reset, self.cancel = recorder, tasks, ask, reset, cancel
        self.timeout_s = timeout_s
        self._finished = asyncio.Event()
        self._stop = ""
        self._task: asyncio.Task | None = None
        self.results: list[dict] = []
        self._last: dict | None = None

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> str:
        if self.running:
            return "a data run is already running"
        self._stop, self.results = "", []
        self._task = asyncio.ensure_future(self._loop())
        return f"data run started: {len(self.tasks)} tasks. Wait for the first task."

    def finish(self, status: str, answer: str) -> str:
        if not self.recorder.active:
            return "no task is open"
        self._last = self.recorder.end("success" if status == "success" else "fail", answer=answer)
        self._finished.set()
        return "saved. Say nothing; the next task comes."

    def stop(self, reason: str) -> str:
        if not self.running:
            return "no data run is running"
        self._stop = reason
        self.cancel(reason)
        self._finished.set()
        return f"data run stopped: {reason}"

    async def wait(self) -> list[dict]:
        if self._task:
            await self._task
        return self.results

    async def _loop(self) -> None:
        for n, task in enumerate(self.tasks, 1):
            if self._stop:
                break
            try:
                await self.reset()
            except Exception as exc:  # noqa: BLE001 - the task starts from where the phone is
                log.warning("reset before task failed: %s", exc)
            self._finished.clear()
            self._last = None
            self.recorder.begin(task["goal"], task_id=task.get("id", ""))
            await self.ask(TASK_PROMPT.format(n=n, total=len(self.tasks), goal=task["goal"]))
            try:
                await asyncio.wait_for(self._finished.wait(), self.timeout_s)
            except asyncio.TimeoutError:
                self.cancel("task time limit")
                self._last = self.recorder.end("timeout", note=f"no finish_task in {self.timeout_s:.0f} s")
            if self.recorder.active:  # stop() came while the task was open
                self._last = self.recorder.end("stopped", note=self._stop)
            status = (self._last or {}).get("end", {}).get("status", "unknown")
            self.results.append({"task_id": task.get("id", ""), "status": status})
        log.info("data run ended after %d task(s)", len(self.results))
