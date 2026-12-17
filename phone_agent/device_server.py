"""Serve any device (iOS bridge, fake phone) on LiveKit: answers device.observe and device.act RPC calls."""

from __future__ import annotations

import json
import logging
import time

from livekit import rtc

from .protocol import RPC_ACT, RPC_OBSERVE, RPC_SCREENSHOT, SCREENSHOT_TOPIC, Command

log = logging.getLogger("device-server")


def serve_device(room: rtc.Room, device) -> None:
    @room.local_participant.register_rpc_method(RPC_OBSERVE)
    async def on_observe(data: rtc.RpcInvocationData) -> str:
        t = time.perf_counter()
        screen = await device.observe()
        log.info("observe %s: %d elements, %.0f ms", screen.snapshot_id, len(screen.elements), (time.perf_counter() - t) * 1e3)
        return screen.to_json()

    @room.local_participant.register_rpc_method(RPC_ACT)
    async def on_act(data: rtc.RpcInvocationData) -> str:
        req = json.loads(data.payload)
        cmd = Command(**req["command"])
        t = time.perf_counter()
        result = await device.act(req.get("snapshot_id", ""), cmd)
        log.info("act %s -> %s, %.0f ms", cmd, result, (time.perf_counter() - t) * 1e3)
        return result.to_json()

    if hasattr(device, "screenshot_jpeg"):
        @room.local_participant.register_rpc_method(RPC_SCREENSHOT)
        async def on_screenshot(data: rtc.RpcInvocationData) -> str:
            # RPC payloads are capped at 15 KB, so the image goes back as a byte stream to the caller.
            t = time.perf_counter()
            jpeg = await device.screenshot_jpeg()
            writer = await room.local_participant.stream_bytes(
                "screen.jpg", total_size=len(jpeg), mime_type="image/jpeg",
                destination_identities=[data.caller_identity], topic=SCREENSHOT_TOPIC)
            await writer.write(jpeg)
            await writer.aclose()
            log.info("screenshot %d bytes, %.0f ms", len(jpeg), (time.perf_counter() - t) * 1e3)
            return json.dumps({"ok": True, "bytes": len(jpeg)})
