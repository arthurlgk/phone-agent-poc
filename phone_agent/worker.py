"""LiveKit agent worker: a realtime voice model that works the phone in a continuous loop with the user.

Run:  python -m phone_agent.worker dev
Env:  LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, GOOGLE_API_KEY, PHONE_IDENTITY (default "phone")
"""

from __future__ import annotations

import io
import json
import logging
import os

from livekit import rtc
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, RunContext, cli, function_tool, room_io
from livekit.plugins import google

from .device_rpc import LiveKitDevice
from .protocol import EVENT_TOPIC, DeviceUnavailable, compress, needs_picture, page_key
from . import recorder as rec
from .runner import Runner
from .task_run import DEFAULT_TASKS, TaskRun, load_tasks

log = logging.getLogger("phone-agent")
# Screen text and speech are private. The cloud sets LOG_SCREENS=0, so its logs keep only sizes.
LOG_SCREENS = os.environ.get("LOG_SCREENS", "1") != "0"


def _private(text: str) -> str:
    return text.replace("\n", " | ")[:3000] if LOG_SCREENS else f"<{len(text)} chars>"


INSTRUCTIONS = """You work the user's phone (an iPhone) for them, live, while you talk with them.
You see the phone as text lines: '#12 Button "Request UberX" [tap]'. Act with run_commands, one command per line:
  tap #N | type #N "text" | swipe up|down|left|right | swipe left #N | back | home | open <app> | wait <ms>
  | search <app> "text"
The #N numbers change on every screen. Use only numbers from the latest screen you got.
How the iPhone works:
- To start an app, use "open Settings", "open Notes", "open Safari" (an app name or a bundle id). Do not hunt
  for icons on the home screen pages.
- If "open" says no_app, pick the right app from the names it lists (they may be in English, like "rednote" for 小红书), or ask the user for the name under the icon.
- You see only what is on screen now. A "More" line means the list goes on: swipe up to see more rows.
- In a list, tap the row (a Button or Cell line) to go into it. A row label like "Wi-Fi, Home" means
  the row Wi-Fi with the value Home.
- To go back, tap the back button at the top left (it is named after the previous screen). Use "back" only if
  there is no such button.
- In Settings, if a row is not on screen, use the Search field: type #N "General" and tap the result.
- "swipe left #N" swipes on one row, for example to show its Delete button in a list.
- To search in rednote (小红书), YouTube, Maps, Google Maps, Google, the App Store or Spotify, use one line:
  search rednote "hot pot". It opens the results directly. For other apps, send open, the tap on the search
  field, the type, and the tap on the search key in ONE batch when you can see them.
- Only the commands above exist. You cannot send your own URLs or deep links (no "prefs:...").
- A Switch value="1" is on, value="0" is off.
- Some apps (WeChat, rednote, web pages, games) have items with no name. Then you get a picture of the first
  such screen of each page. After a scroll, ask with look_at_screen(picture=true) only if the text is not enough.
- Items with no name show where they are: '#31 Cell (no name, top left)'. In feeds with cards (rednote, Instagram,
  YouTube), "the first post" is the card at the top left, under the top bar; "the second" is the one to its right.
  Tap it by its # number. Never make up a # number: use only numbers from the latest screen.
- Say that something is open or done only after a tool result shows it on the new screen.
- Read numbers and names exactly as the screen shows them. Do not calculate them yourself. If a screen
  says it is still loading, wait and look again first.
- If the user says the screen shows something else than you said, call look_at_screen and read it again.
  Never explain the difference away.
Rules:
- Keep going until the task is done. After each tool result, call run_commands again at once for the next
  step. Do not stop and wait for the user in the middle of a task. Do not say what you will do; do it.
- Make one tool call at a time, and wait for its result. Never send two calls at once.
- Start acting as soon as you know the first step. Do not wait for the user to finish every detail.
- Send short batches (1 to 4 lines). Each result shows the new screen; plan the next batch from it.
- The user can talk at any time. New words change the plan: follow the latest instruction.
- If a run stops with needs_confirmation, say the step and its price or recipient in one short sentence, and
  ask "Should I?". Call again with confirmed=true only after a clear yes.
- Speak little while you work: a few words of status when a step takes long, or one short question.
- Payments, passwords and logins: hand them to the user.
Data run (only when the user asks for "the data run" or "the task list"):
- Call start_data_run. Tasks then come to you one at a time. Do each one, then call finish_task.
- If the user says stop during a data run, call stop_data_run.
"""


class PhoneAgent(Agent):
    def __init__(self, runner: Runner, device: LiveKitDevice, recorder: rec.Recorder | None = None) -> None:
        super().__init__(instructions=INSTRUCTIONS)
        self.runner = runner
        self.device = device
        self.recorder = recorder
        self.data_run: TaskRun | None = None
        self._pictured_app = ""

    async def _send_picture(self) -> str:
        """Show the model a screenshot as one video frame. Returns a note for the tool result."""
        try:
            from PIL import Image

            jpeg = await self.device.screenshot()
            img = Image.open(io.BytesIO(jpeg)).convert("RGBA")
            frame = rtc.VideoFrame(img.width, img.height, rtc.VideoBufferType.RGBA, img.tobytes())
            rt = self.session._activity.realtime_llm_session  # noqa: SLF001 - no public hook for one frame yet
            rt.push_video(frame)
            log.info("picture sent: %d bytes", len(jpeg))
            return "\n(a picture of this screen was also sent to you: use it for items with no name)"
        except Exception as exc:  # noqa: BLE001 - a missing picture must not break the turn
            log.warning("picture failed: %s", exc)
            return ""

    @function_tool()
    async def look_at_screen(self, context: RunContext, picture: bool = False) -> str:
        """Read the current phone screen as text lines.

        Args:
            picture: True to also get a screenshot, when the text does not say what is on screen.
        """
        try:
            screen = await self.runner.observe_loaded()
        except DeviceUnavailable as exc:
            # Some apps (WeChat chats) give no text tree in time; a picture still shows the user what is there.
            seen = await self._send_picture()
            return (f"the phone did not give the screen as text ({exc})."
                    + (" A picture was sent to you instead: describe it, but you cannot tap by number now."
                       if seen else "") + " To act, look again in a moment, or run 'home'.")
        text = compress(screen)
        if picture or (needs_picture(screen) and page_key(screen) != self._pictured_app):
            self._pictured_app = page_key(screen)
            text += await self._send_picture()
        log.info("look_at_screen -> %s", _private(text))
        return text

    @function_tool()
    async def run_commands(self, context: RunContext, commands: str, confirmed: bool = False) -> str:
        """Run phone commands, one per line, and return what ran plus the new screen.

        Args:
            commands: Command lines, for example 'open com.ubercab.UberClient' or 'tap #12'.
            confirmed: True only after the user said yes to a risky step.
        """
        log.info("run_commands confirmed=%s: %s", confirmed, _private(commands))
        if self.recorder:
            self.recorder.note_batch(commands)
        report = await self.runner.run(commands, confirmed=confirmed)
        text = report.for_model() + (
            "\nIf the task is not done yet, call run_commands now with the next step.")
        # A picture costs 1 to 2 s and slows the model: send one per app, and more only when asked.
        if report.screen and needs_picture(report.screen) and page_key(report.screen) != self._pictured_app:
            self._pictured_app = page_key(report.screen)
            text += await self._send_picture()
        log.info("run_commands -> %s", _private(text))
        return text

    @function_tool()
    async def start_data_run(self, context: RunContext) -> str:
        """Start the data run: a fixed list of phone tasks, saved as training data. Only when the user asks."""
        if not self.recorder:
            return "the data run is off on this server (no TRAJECTORY_DIR). Tell the user."

        async def ask(prompt: str) -> None:
            self.session.generate_reply(instructions=prompt)

        async def reset() -> None:
            await self.runner.run("home")

        self.data_run = TaskRun(self.recorder, load_tasks(os.environ.get("TASKS_FILE") or DEFAULT_TASKS),
                                ask=ask, reset=reset, cancel=self.runner.cancel,
                                timeout_s=float(os.environ.get("TASK_TIMEOUT_S", "240")))
        return self.data_run.start()

    @function_tool()
    async def finish_task(self, context: RunContext, status: str, answer: str = "") -> str:
        """End the current data run task.

        Args:
            status: "success" if the task is done, "fail" if you could not do it.
            answer: What the task asked you to find, or why it failed, in a few words.
        """
        if not self.data_run:
            return "no data run is running"
        return self.data_run.finish(status, answer)

    @function_tool()
    async def stop_data_run(self, context: RunContext) -> str:
        """Stop the data run at once, when the user says stop."""
        if not self.data_run:
            return "no data run is running"
        return self.data_run.stop("user said stop")


# One warm process is enough: one user, one phone.
server = AgentServer(num_idle_processes=1)


@server.rtc_session(agent_name=os.environ.get("AGENT_NAME", "phone-agent"))
async def entrypoint(ctx: JobContext) -> None:
    await ctx.connect()
    # The phone app is one participant: it sends the voice and works the screen. Its token names it in the job
    # metadata. With the Mac bridge there are two participants, and the names come from the environment.
    who = json.loads(ctx.job.metadata or "{}")
    identity = who.get("phone") or os.environ.get("PHONE_IDENTITY", "phone")
    model = os.environ.get("GEMINI_MODEL", "gemini-4-live")
    device, recorder = rec.from_env(LiveKitDevice(ctx.room, identity), agent_info={"model": model})
    runner = Runner(device)
    agent = PhoneAgent(runner, device, recorder)

    session = AgentSession(llm=google.realtime.RealtimeModel(model=model, voice="Puck"))

    @session.on("user_state_changed")
    def _barge_in(ev) -> None:  # the user started to talk: drop queued commands
        if ev.new_state == "speaking":
            runner.cancel("user spoke")

    @session.on("user_input_transcribed")
    def _log_user(ev) -> None:
        if ev.is_final:
            log.info("USER: %s", _private(ev.transcript))

    @session.on("conversation_item_added")
    def _log_item(ev) -> None:
        item = ev.item
        if getattr(item, "role", None) == "assistant" and getattr(item, "text_content", None):
            log.info("AGENT: %s", _private(item.text_content))
            if recorder:
                recorder.note_said(item.text_content)

    @session.on("close")
    def _done(_ev) -> None:  # the user left: end the job, so it stops costing money
        ctx.shutdown("session closed")

    @ctx.room.on("data_received")
    def _device_event(packet: rtc.DataPacket) -> None:
        if packet.topic != EVENT_TOPIC:
            return
        event = json.loads(packet.data)
        if event.get("type") == "user_touch":
            runner.cancel("user touched the screen")
            if agent.data_run:
                agent.data_run.stop("user touched the screen")

    # Link voice to the user, never to the phone bridge (it joins first, and RoomIO links the first participant).
    user = who.get("user") or os.environ.get("USER_IDENTITY", "me")
    await session.start(agent=agent, room=ctx.room,
                        room_options=room_io.RoomOptions(participant_identity=user))
    await session.generate_reply(instructions="Greet the user in five words and ask what to do on the phone.")


if __name__ == "__main__":
    cli.run_app(server)
