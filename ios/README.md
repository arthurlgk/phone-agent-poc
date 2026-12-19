# Self Start: the phone-only iPhone app

One app, one Talk button. The app turns on its local VPN, starts the runner on the phone, gets a token from the
sign-in service, and joins a LiveKit room. The cloud agent joins the same room, and calls the app to read the
screen and tap (PROTOCOL.md). No program runs on a Mac.

| Part | Where |
| --- | --- |
| Talk screen, setup | `app/Sources/App.swift` |
| Voice, transcript, RPC answers | `app/Sources/VoiceSession.swift` |
| VPN, runner start, silent audio | `app/Sources/PhoneControl.swift`, `app/Tunnel`, `rust` |
| Read the screen, tap (port of `bridge_ios/wda.py`) | `app/Device` |
| Sign-in service (Railway service `sign-in`) | `phone_agent/token_server.py` |

**Status:** works in the iOS Simulator with a fake runner. Not yet tested on a phone.

- Build: `cargo build --release --lib --target aarch64-apple-ios` in `rust`, then `xcodegen` and `xcodebuild` in `app`.
- Access code: copy `setup.json` (`{"url":"https://…","code":"…"}`, ignored by git) to the app's Documents. The app moves
  it to the Keychain and deletes the file. Or type both in Setup.
- Simulator check: `tests/fake_runner.py`, with the launch arguments `-talk -nomic`.
- Deploy: `railway up --ci --service sign-in` and `railway up --ci --service voice-agent` from the repo root.
- Known limits: one USB pairing is needed. After a phone restart the developer disk image is gone, and the app cannot
  mount it yet. Only one VPN can be on.

The notes below are from the first probe. They explain how the runner start works.

# iPhone runner test, part 2: start the runner from the phone

Goal: an app on the iPhone starts the installed WebDriverAgent runner with no Mac at run time.
Status: WORKS after a one-time USB pairing. The app starts the runner with no starter process on the Mac.
Open: a long phone lock, phone restart (disk image), long background runs.

## Parts
- `vendor/idevice`: jkcoxson/idevice 49e9584 (0.1.68, MIT), patched with `run_over_rsd` in `xctest/mod.rs`.
- `rust`: pairing, tunnel, disk image check and runner start, as a C library and a Mac CLI.
- `app`: the Self Start test app and its local-only VPN extension (`xcodegen generate` first).

## Results (iPhone 16 Pro, iOS 27.3)
| Step | Result |
|---|---|
| Pair from Settings with no computer | Not offered. Developer > Paired Computers lists no other devices. Tried this app, our Mac CLI and pymobiledevice3 |
| Pair once over USB (`idevice-tools rppairing pair`) | Works. The file is copied into the app |
| Mac CLI over Wi-Fi with that file | Works: verify + tunnel in 457 ms, 1 disk image mounted |
| App to 127.0.0.1:49152 and to its own Wi-Fi address | Fails: "device socket io failed". Likely cause: the phone refuses peers that are itself. Not proven |
| App through its own local VPN (10.7.0.1) | Works: pair-verify 32 ms, tunnel + RSD 159 ms, 1 disk image mounted |
| App starts the runner | Works: runner ready about 1 s after connect. `/status` ready from inside the app and from the Mac over Wi-Fi |
| Self Start in the background (silent audio) | Runner kept working while the benchmark ran in Settings |
| Short phone lock (about 25 s) | Runner answered during the lock and read the screen after it. Same session, no restart |
| Tap step median (`scripts/bench_steps.py`, 3 rounds) | 1637 ms. Part 1, other day: pymobiledevice3 1609 ms, xcodebuild 1568 ms |

## How the VPN works
`app/Tunnel` routes only 10.7.0.1 and returns each packet with source and destination swapped. The
phone then accepts the app as an outside peer (10.7.0.2 -> 10.7.0.1). Direct connections fail.

## Things to know
- `devicectl ... launch --terminate-existing` also stops the VPN extension, but iOS can still report
  "connected" for a moment. `vpnOn` therefore always stops the VPN and starts it again.
- The test launches the app from the Mac with `-autovpn -start`. This replaces the taps only. The
  buttons "Turn on local VPN" and "Start runner" run the same code.
- iOS allows one active VPN. Signing needs the Network Extensions capability (paid team).
- The runner start can make iOS ask for the passcode (UI automation).

The pairing file is a secret. It is not in git.
