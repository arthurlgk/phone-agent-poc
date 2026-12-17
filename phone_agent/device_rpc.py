"""The device as seen from the worker: LiveKit RPC calls to the phone participant."""

from __future__ import annotations

import json

from livekit import rtc

from .protocol import RPC_ACT, RPC_OBSERVE, VERSION, ActResult, Command, Screen


class LiveKitDevice:
    def __init__(self, room: rtc.Room, identity: str, timeout: float = 20.0) -> None:
        self.room, self.identity, self.timeout = room, identity, timeout

    async def observe(self) -> Screen:
        raw = await self.room.local_participant.perform_rpc(
            destination_identity=self.identity, method=RPC_OBSERVE, payload="{}", response_timeout=self.timeout
        )
        return Screen.from_json(raw)

    async def act(self, snapshot_id: str, command: Command) -> ActResult:
        payload = json.dumps({"v": VERSION, "snapshot_id": snapshot_id, "command": command.to_dict()})
        try:
            raw = await self.room.local_participant.perform_rpc(
                destination_identity=self.identity, method=RPC_ACT, payload=payload, response_timeout=self.timeout
            )
        except rtc.RpcError as exc:
            return ActResult(False, "device_error", exc.message)
        return ActResult.from_json(raw)
