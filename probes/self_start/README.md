# iPhone runner test, part 2: start the runner from the phone

Goal: an app on the iPhone starts the installed WebDriverAgent runner with no Mac at run time.
Status: in progress. The app has NOT started the runner yet.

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
| App through the local VPN (10.7.0.1) | Not tested. Builds unsigned; signing needs a Network Extensions profile |

The pairing file is a secret. It is not in git.
