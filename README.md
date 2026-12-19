# Phone agent proof of concept

A realtime voice agent that sees the phone screen and taps, types and swipes while the user talks to it. The user can
talk over the agent, change the goal or take over the screen at any time. The agent stops and follows the latest words.

```
 user voice  <──── LiveKit room ────>  agent worker (Python, LiveKit Agents + Gemini Live)
                         │                     │ tools: look_at_screen, run_commands
                         │   RPC device.observe / device.act, events on "device.event"
                         ▼
                  device client  ── stage 1: Mac bridge + WebDriverAgent (iPhone, Developer Mode)
                                 ── stage 2: on-phone iOS app with self-pairing (plan)
                                 ── Android: Accessibility service app (skeleton)
```

[PROTOCOL.md](PROTOCOL.md) describes the link between the worker and a device client.

## What is in the repo

| Path | What it is | State |
| --- | --- | --- |
| `phone_agent/protocol.py` | Device protocol v1: screen, element, command, result, stale check | Unit tested |
| `phone_agent/runner.py` | Runs command lines, stops on barge-in, holds risky taps for a voice yes | Unit tested |
| `phone_agent/worker.py` | LiveKit agent worker with the realtime model and the two tools | Imports OK, not run with a model |
| `phone_agent/device_rpc.py`, `device_server.py` | The two ends of the LiveKit RPC link | Tested end to end on a local LiveKit server |
| `bridge_ios/` | Stage 1 iOS client: reads and drives the iPhone through WebDriverAgent | Tested with a fake WDA only |
| `android/` | Android client: Accessibility service, same protocol | Not compiled |
| `tests/` | Unit tests and a fake phone | 8 tests pass |
| `scripts/e2e_local.py` | LiveKit RPC test with the fake phone, no model | Passes |

## Run the tests

```bash
uv sync
uv run pytest
livekit-server --dev &            # https://github.com/livekit/livekit/releases
uv run python scripts/e2e_local.py
```

The local end-to-end test gave a median `device.observe` round trip of 3.7 ms on a local server. A real phone adds
the WDA or Accessibility read time.

## Run stage 1 on an iPhone

You need a Mac with Xcode, an iPhone and a LiveKit project (LiveKit Cloud or self-hosted).

1. On the iPhone, turn on Developer Mode: Settings > Privacy & Security > Developer Mode. The phone restarts.
2. On the Mac, get WebDriverAgent: `git clone https://github.com/appium/WebDriverAgent`.
3. Open `WebDriverAgent.xcodeproj`. Set your team on the `WebDriverAgentRunner` target. Change the bundle id if Xcode asks.
4. Start the runner on the phone:
   `xcodebuild -project WebDriverAgent.xcodeproj -scheme WebDriverAgentRunner -destination 'id=<UDID>' test`
5. Forward the port over USB: `iproxy 8100 8100` (from `brew install libimobiledevice`).
6. Check it: `curl http://127.0.0.1:8100/status`.
7. Set the environment:
   `export LIVEKIT_URL=wss://... LIVEKIT_API_KEY=... LIVEKIT_API_SECRET=... GOOGLE_API_KEY=...`
8. Start the agent worker: `uv run python -m phone_agent.worker dev`.
9. Start the bridge: `uv run python -m bridge_ios.bridge --room phone-test`.
10. Make a user token: `uv run python scripts/make_token.py --room phone-test --identity me`.
11. Open https://agents-playground.livekit.io, pick a manual connection, and paste the URL and the token.
12. Talk. For example: "Open Uber and get me a ride to the airport." Then talk over it: "No, make it UberXL."

Done when: the agent taps on the iPhone while you talk, stops when you talk over it, and asks before "Request".

Optional settings: `GEMINI_MODEL` (default `gemini-4-live`), `AGENT_NAME` (default `phone-agent`),
`PHONE_IDENTITY` (default `phone`).

## Run the agent in the cloud (no agent on the Mac)

The worker runs on Railway: project `phone-agent`, service `voice-agent`, built from `Dockerfile`. It connects
out to LiveKit Cloud, so it needs no public address. The keys are Railway variables. `LOG_SCREENS=0` keeps
screen text and speech out of the logs.

1. Deploy the current folder: `railway up --ci`.
2. Start the bridge: `uv run --env-file .env python -m bridge_ios.bridge --room phone-test --wda http://<phone ip>:8100`.
3. Start a voice session: `uv run --env-file .env python scripts/session.py`.
4. Serve the page: `python3 -m http.server 8765 --bind 127.0.0.1 -d scripts/join`. Open http://localhost:8765.

Do not start a local worker with the same `.env`: LiveKit would share the sessions between both workers.

## Stage 2 plan: no Mac

WhalePhone shows the path. The app pairs with its own iPhone as a Wi-Fi computer and then uses the developer services.

1. Build an iOS app that asks for Developer Mode and Local Network permission.
2. The app pairs with its own phone over the local network, as StikDebug and WhalePhone do.
3. The app starts the WebDriverAgent runner on the phone through the developer services.
4. Move `bridge_ios` logic into the app: WDA calls on `127.0.0.1:8100`, LiveKit Swift SDK for the room.
5. The protocol does not change. The worker does not change.

Done when: the full stage 1 test passes with no Mac in the loop.

## Android path

`android/` is a skeleton of the same device client on the Accessibility API.

1. Set `LIVEKIT_URL` and `LIVEKIT_TOKEN` in `android/app/build.gradle.kts`. Make the token with
   `scripts/make_token.py --identity phone`, so that the phone token also dispatches the agent.
2. Build and install: open `android/` in Android Studio and run it on a phone or an emulator.
3. Turn on the service: Settings > Accessibility > Phone Agent control.
4. Start the worker as in stage 1. Talk to the phone: the phone client publishes the microphone.

Done when: the same worker drives the Android phone with no change to Python code.

Known gaps in the Android skeleton:

- The code is not compiled. Check the LiveKit Android SDK names `registerRpcMethod` and `publishData` against the version.
- It does not send `user_touch` yet. It must tell a user tap from its own tap first.
- It reads only the active window. Keyboards and system dialogs are other windows.
- Distribution is a sideloaded APK from a verified developer account, not Google Play. Play policy does not allow
  autonomous AI actions through the Accessibility API.

## Not tested yet

- A real realtime model session (Gemini Live) with the tools.
- A real iPhone with WebDriverAgent.
- The Android app on any device.
