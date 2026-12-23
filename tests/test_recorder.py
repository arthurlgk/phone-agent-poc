import asyncio
import json

import pytest

from phone_agent.protocol import Element, Screen
from phone_agent.recorder import Recorder, RecordingDevice
from phone_agent.runner import Runner
from phone_agent.task_run import TaskRun, load_tasks
from tests.fake_phone import FakePhone

pytestmark = pytest.mark.asyncio


class PicturePhone(FakePhone):
    async def screenshot(self) -> bytes:
        return b"\xff\xd8fake-jpeg"


def episode(tmp_path):
    (folder,) = [p for p in tmp_path.iterdir() if p.is_dir()]
    return folder, json.loads((folder / "episode.json").read_text())


async def test_records_steps_with_planned_screen_and_picture(tmp_path):
    rec = Recorder(tmp_path)
    phone = PicturePhone()
    r = Runner(RecordingDevice(phone, rec))
    rec.begin("Find a ride to the airport", task_id="t1")
    await r.observe()
    rec.note_batch('type #1 "airport"\ntap #2')
    await r.run('type 1 "airport"\ntap 2')
    rec.end("success", answer="UberXL $32")
    folder, ep = episode(tmp_path)
    assert [s["action"]["op"] for s in ep["steps"]] == ["type", "tap"]
    first, second = ep["steps"]
    assert first["screen"]["elements"][0]["label"] == "Where to?"
    assert first["screenshot"] == "000.jpg" and (folder / "000.jpg").read_bytes().startswith(b"\xff\xd8")
    assert second["point_1000"] == [round(195 * 1000 / 390), round(182 * 1000 / 844)]
    assert first["batch"].startswith("type #1") and first["result"] == {"ok": True, "error": None, "detail": None}
    assert ep["end"]["status"] == "success" and ep["end"]["steps"] == 2 and ep["goal"].startswith("Find a ride")


async def test_records_nothing_outside_an_episode(tmp_path):
    rec = Recorder(tmp_path)
    r = Runner(RecordingDevice(PicturePhone(), rec))
    await r.observe()
    await r.run('type 1 "airport"')
    assert list(tmp_path.iterdir()) == []


class SecretPhone(PicturePhone):
    def _screen(self) -> Screen:
        s = Screen("ios", "com.example", 390, 844, [Element(1, "SecureTextField", "Password", actions=["tap", "type"],
                                                            rect=(20, 100, 350, 44))])
        self.snapshots[s.snapshot_id] = s
        return s

    async def act(self, snapshot_id, cmd):
        from phone_agent.protocol import ActResult
        return ActResult(True)


async def test_secret_text_and_picture_are_not_saved(tmp_path):
    rec = Recorder(tmp_path)
    r = Runner(RecordingDevice(SecretPhone(), rec))
    rec.begin("log in")
    await r.observe()
    await r.run('type 1 "hunter2"')
    rec.end("fail")
    folder, ep = episode(tmp_path)
    assert "hunter2" not in (folder / "episode.json").read_text()
    assert ep["steps"][0]["action"]["text"] == "<secret>" and ep["steps"][0]["screenshot"] is None


async def test_device_error_turns_fail_into_infra_error(tmp_path):
    from phone_agent.protocol import ActResult

    class BrokenPhone(PicturePhone):
        async def act(self, snapshot_id, cmd):
            return ActResult(False, "device_error", "runner stopped")

    rec = Recorder(tmp_path)
    r = Runner(RecordingDevice(BrokenPhone(), rec))
    rec.begin("x")
    await r.observe()
    await r.run("tap 2")
    assert rec.end("fail")["end"]["status"] == "infra_error"


async def test_data_run_saves_one_episode_per_task(tmp_path):
    rec = Recorder(tmp_path)
    phone = PicturePhone()
    r = Runner(RecordingDevice(phone, rec))
    tasks = [{"id": "a", "goal": "search the airport"}, {"id": "b", "goal": "go back"}, {"id": "c", "goal": "slow"}]

    async def ask(prompt: str) -> None:  # a fake model: does task a and b, never ends task c
        async def work() -> None:
            await r.observe()
            if "airport" in prompt:
                await r.run('type 1 "airport"\ntap 2')
                run.finish("success", "rides shown")
            elif "go back" in prompt:
                await r.run("back")
                run.finish("fail", "nothing to go back to")
        asyncio.ensure_future(work())

    async def reset() -> None:
        phone.page = "home"

    run = TaskRun(rec, tasks, ask=ask, reset=reset, cancel=r.cancel, timeout_s=0.3)
    assert run.start().startswith("data run started: 3 tasks")
    results = await run.wait()
    assert [x["status"] for x in results] == ["success", "fail", "timeout"]
    goals = sorted(json.loads((p / "episode.json").read_text())["goal"] for p in tmp_path.iterdir())
    assert goals == ["go back", "search the airport", "slow"]


async def test_stop_ends_the_run(tmp_path):
    rec = Recorder(tmp_path)
    r = Runner(RecordingDevice(PicturePhone(), rec))

    async def ask(prompt: str) -> None:
        asyncio.get_running_loop().call_later(0.05, run.stop, "user touched the screen")

    async def reset() -> None:
        pass

    run = TaskRun(rec, [{"goal": "a"}, {"goal": "b"}], ask=ask, reset=reset, cancel=r.cancel, timeout_s=5)
    run.start()
    assert await run.wait() == [{"task_id": "", "status": "stopped"}]


async def test_task_list_loads():
    tasks = load_tasks()
    assert len(tasks) == 20 and all(t["id"] and t["goal"] for t in tasks)
