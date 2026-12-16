"""Serve any device (iOS bridge, fake phone) on LiveKit: answers device.observe and device.act RPC calls."""

from __future__ import annotations

import json
import logging
import time

from livekit import rtc

from .protocol import RPC_ACT, RPC_OBSERVE, Command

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
