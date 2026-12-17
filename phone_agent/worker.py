"""LiveKit agent worker: a realtime voice model that works the phone in a continuous loop with the user.

Run:  python -m phone_agent.worker dev
Env:  LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET, GOOGLE_API_KEY, PHONE_IDENTITY (default "phone")
"""

from __future__ import annotations

import json
import logging
import os

from livekit import rtc
from livekit.agents import Agent, AgentServer, AgentSession, JobContext, RunContext, cli, function_tool, room_io
from livekit.plugins import google

from .device_rpc import LiveKitDevice
from .protocol import EVENT_TOPIC, compress
from .runner import Runner

log = logging.getLogger("phone-agent")

INSTRUCTIONS = """You work the user's phone (an iPhone) for them, live, while you talk with them.
You see the phone as text lines: '#12 Button "Request UberX" [tap]'. Act with run_commands, one command per line:
  tap #N | type #N "text" | swipe up|down|left|right | back | home | open <app> | wait <ms>
The #N numbers change on every screen. Use only numbers from the latest screen you got.
How the iPhone works:
- To start an app, use "open Settings", "open Notes", "open Safari" (an app name or a bundle id). Do not hunt
  for icons on the home screen pages.
- You see only what is on screen now. A "More" line means the list goes on: swipe up to see more rows.
- In a list, tap the row (a Button or Cell line) to go into it. A row label like "Wi-Fi, Home" means
  the row Wi-Fi with the value Home.
- To go back, tap the back button at the top left (it is named after the previous screen). Use "back" only if
  there is no such button.
- In Settings, if a row is not on screen, use the Search field: type #N "General" and tap the result.
- A Switch value="1" is on, value="0" is off.
Rules:
- Start acting as soon as you know the first step. Do not wait for the user to finish every detail.
- Send short batches (1 to 4 lines). Each result shows the new screen; plan the next batch from it.
- The user can talk at any time. New words change the plan: follow the latest instruction.
- If a run stops with needs_confirmation, say the step and its price or recipient in one short sentence, and
  ask "Should I?". Call again with confirmed=true only after a clear yes.
- Speak little while you work: a few words of status when a step takes long, or one short question.
- Payments, passwords and logins: hand them to the user.
"""


class PhoneAgent(Agent):
    def __init__(self, runner: Runner) -> None:
        super().__init__(instructions=INSTRUCTIONS)
        self.runner = runner

    @function_tool()
    async def look_at_screen(self, context: RunContext) -> str:
        """Read the current phone screen as text lines."""
        text = compress(await self.runner.observe())
        log.info("look_at_screen -> %s", text.replace("\n", " | ")[:600])
        return text

    @function_tool()
    async def run_commands(self, context: RunContext, commands: str, confirmed: bool = False) -> str:
        """Run phone commands, one per line, and return what ran plus the new screen.

        Args:
            commands: Command lines, for example 'open com.ubercab.UberClient' or 'tap #12'.
            confirmed: True only after the user said yes to a risky step.
        """
        log.info("run_commands confirmed=%s: %s", confirmed, commands.replace("\n", " ; "))
        report = await self.runner.run(commands, confirmed=confirmed)
        text = report.for_model()
        log.info("run_commands -> %s", text.replace("\n", " | ")[:600])
        return text


server = AgentServer()


@server.rtc_session(agent_name=os.environ.get("AGENT_NAME", "phone-agent"))
async def entrypoint(ctx: JobContext) -> None:
    await ctx.connect()
    identity = os.environ.get("PHONE_IDENTITY", "phone")
    runner = Runner(LiveKitDevice(ctx.room, identity))

    session = AgentSession(llm=google.realtime.RealtimeModel(model=os.environ.get("GEMINI_MODEL", "gemini-4-live"), voice="Puck"))

    @session.on("user_state_changed")
    def _barge_in(ev) -> None:  # the user started to talk: drop queued commands
        if ev.new_state == "speaking":
            runner.cancel("user spoke")

    @session.on("user_input_transcribed")
    def _log_user(ev) -> None:
        if ev.is_final:
            log.info("USER: %s", ev.transcript)

    @session.on("conversation_item_added")
    def _log_item(ev) -> None:
        item = ev.item
        if getattr(item, "role", None) == "assistant" and getattr(item, "text_content", None):
            log.info("AGENT: %s", item.text_content)

    @ctx.room.on("data_received")
    def _device_event(packet: rtc.DataPacket) -> None:
        if packet.topic != EVENT_TOPIC:
            return
        event = json.loads(packet.data)
        if event.get("type") == "user_touch":
            runner.cancel("user touched the screen")

    # Link voice to the user, never to the phone bridge (it joins first, and RoomIO links the first participant).
    user = os.environ.get("USER_IDENTITY", "me")
    await session.start(agent=PhoneAgent(runner), room=ctx.room,
                        room_options=room_io.RoomOptions(participant_identity=user))
    await session.generate_reply(instructions="Greet the user in five words and ask what to do on the phone.")


if __name__ == "__main__":
    cli.run_app(server)
