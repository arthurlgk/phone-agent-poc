# iPhone runner test, part 1: start WebDriverAgent without Xcode

Goal: start the already-installed WDA runner (`ai.luka.gekai.WebDriverAgentRunner.xctrunner`)
with an open-source client (pymobiledevice3 11.78.1) in place of `xcodebuild test`.
This is what the future iPhone app must do on the phone itself (part 2).

Run: `probes/runner_start/start_runner.sh` (keep it running).

## Result (iPhone 16 Pro, iOS 27.3, Wi-Fi only, 2026-12-17)

| Check | pymobiledevice3 | xcodebuild |
|---|---|---|
| Runner ready (`/status` ready=true) | yes, 8.2 s | yes, 14 s |
| xcodebuild process | none | yes |
| Tap step median (bench_steps.py, 3 rounds) | 1609 ms | 1568 ms (same hour); 1439 ms earlier |
| Open Settings median | 3354 ms | 2986 ms |
| Runner after the Mac-side process stops | stops within 5 s | (same: tied to xcodebuild) |

Tap speed is the same within noise: the runner is the same binary; only the starter differs.
The Xcode GUI app was open (Gekai's sign-in session) but not used; no xcodebuild ran.

## What needed the Mac (spec for part 2)

| Step | How it was done here | Mac-only input | On-phone equivalent to test |
|---|---|---|---|
| Pairing record | Existing Xcode Wi-Fi pairing, held by macOS `remoted` | the host's RemotePairing identity (keychain) | iOS 27 Settings > Developer > Paired Macs > Other Devices (device-started pairing), or a pairing file |
| Tunnel to developer services | `--native`: rides `remoted`'s tunnel. No sudo, no password | `remoted` | Own userspace tunnel (TLS-PSK over TCP) through a loopback VPN, as StikDebug/LocalDevVPN do |
| Developer disk image | Already mounted (personalized DDI, by Xcode earlier) | DDI files from Xcode; personalization signed by Apple's TSS server | Download DDI + ask TSS from the app; mount via mobile_image_mounter. Stays mounted until reboot |
| Developer Mode | Already on | none | user turns it on once |
| Runner install | Already installed by Xcode, dev-signed with team profile | signing identity + provisioning profile | ship inside our app's install (ad hoc / dev profile) |
| Runner launch | `developer dvt xcuitest <bundle>`: testmanagerd + DVT instruments (launch runner, start test plan) | none beyond the tunnel | same protocol from the app over the tunnel |
| Keep alive | pymobiledevice3 process must stay connected | none | our app must hold the testmanagerd session (background audio keeps it alive) |

Sudo, passwords and phone taps: none needed in part 1.
