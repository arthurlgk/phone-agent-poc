# Device protocol v1

The agent worker talks to one device client over LiveKit. A device client is the iOS bridge (stage 1), the on-phone
iOS app (stage 2) or the Android Accessibility app. The worker does not know which client it talks to.

`phone_agent/protocol.py` is the reference. `android/.../Protocol.kt` is a copy. Change both together.

## Participants

| Identity | What it is |
| --- | --- |
| `phone` (env `PHONE_IDENTITY`) | The device client. It answers RPC calls and sends events |
| agent | The LiveKit agent worker. It runs the realtime voice model and calls the device |
| user | The person. On Android the phone client also publishes the user's microphone |

## RPC calls from the worker to the device

| Method | Request payload | Response payload |
| --- | --- | --- |
| `device.observe` | `{}` | Screen JSON |
| `device.act` | `{"v":1,"snapshot_id":"<id>","command":{...}}` | ActResult JSON |

Screen JSON:

```json
{"v":1,"platform":"ios","app":"com.ubercab.UberClient","width":390,"height":844,"snapshot_id":"979c1f9d29",
 "elements":[{"id":3,"type":"Button","label":"Request UberXL","value":"","hint":"","rect":[16,760,358,52],
              "enabled":true,"actions":["tap"]}]}
```

- `rect` is `[x, y, width, height]` in screen points (iOS) or pixels (Android).
- `id` is valid for one snapshot only.
- The device makes `snapshot_id`. It changes when the elements change.

Command JSON: `{"op":"tap","target":3}`. The fields are `op`, `target`, `text`, `direction`, `app` and `ms`.

ActResult JSON: `{"ok":true}` or `{"ok":false,"error":"stale_target","detail":"..."}`.

| Error | Meaning |
| --- | --- |
| `stale_target` | The screen changed after the plan, and the planned element moved or is gone |
| `no_target` | The element id is not on the screen |
| `unsupported` | The device does not know the command |
| `device_error` | The device failed, or the RPC call failed |

## Stale check

The model plans on snapshot A. The device can be on snapshot B when the command arrives. Then the device finds the
element in B with the same type, label and rect as element `#N` in A. If no element matches, the device returns
`stale_target` and does not act. The device keeps its last 5 snapshots for this check.

## Events from the device to the worker

The device publishes these on the data topic `device.event`.

| Event | When |
| --- | --- |
| `{"type":"screen_changed","snapshot_id":"<id>"}` | The screen changed |
| `{"type":"user_touch"}` | The user touched the screen. The worker stops the current plan |

## Command lines from the model

The model writes one command on each line. The worker parses the lines and sends them one at a time.

```
tap #N
type #N "text"
swipe up|down|left|right
back
home
open <bundle id or package name>
wait <ms>          (maximum 5000)
```

## Rules in the worker

1. Before each line, the worker checks for a stop. The user spoke or touched the screen: the worker skips the rest.
2. A tap on a label such as pay, buy, send, delete, book, confirm or request needs `confirmed=true`. The model
   asks the user first and calls again after a clear yes.
3. After each command except `type`, the worker reads the screen again. The model always gets a fresh screen at the end.
