# Way-2 probe: control the iPhone through the developer accessibility service

Question: can we read and press UI elements in other apps through the developer
accessibility service (`com.apple.accessibility.axAuditDaemon`, what Xcode's Accessibility
Inspector uses), with no XCTest and no WebDriverAgent?

Setup: pymobiledevice3 11.78.1. On macOS, `--native` rides Apple's own `remoted` tunnel,
so no root and no new pairing were needed (the phone was already paired with Xcode over Wi-Fi).

```
uv run pymobiledevice3 developer accessibility list-items --native
uv run python probe_press.py "Notifications"
```

## Result (iPhone 16 Pro, iOS 27.3, Wi-Fi, 2026-12-17)

| Check | Result |
|---|---|
| Connect (native tunnel + service) | works, about 0.5 s |
| Read elements | works: VoiceOver-style captions ("Wi-Fi, Fios-gqJP5, Button", "Airplane Mode, 0, Button, Toggle"), about 1 s for 14 items |
| Read: positions (rects) | not in the walk output; the walk moves the inspector focus and scrolls the list |
| Press an element in Settings | **does not work**: the call is accepted (1 ms, no reply), the screen does not change (checked with WDA) |

pymobiledevice3 documents `perform_press` as working only for processes with the
`task_for_pid-allow` entitlement, which means debuggable (development-signed) apps, not Apple
apps or App Store apps. That matches what we saw.

Retry (phone confirmed unlocked by WDA `/wda/locked` = false): the read found all 38 items,
`perform_press` on "Wi-Fi, Fios-gqJP5, Button" had no effect, and pressing while the inspector
focus sits on that row (`probe_press_focused.py`) had no effect either. WDA still saw the Settings
main page both times.

## Conclusion

Way 2 can **read** other apps without XCTest, but it cannot **press** in them. To tap in other
apps we still need an XCTest runner (WebDriverAgent, or our own smaller runner).
A possible mix: read through this service, tap through a small runner. Reads here were not
faster than WDA (about 1 s), so the gain is small.
