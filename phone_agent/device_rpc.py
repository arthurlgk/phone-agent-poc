"""The device as seen from the worker: LiveKit RPC calls to the phone participant."""

from __future__ import annotations

import asyncio
import json

from livekit import rtc

from .protocol import RPC_ACT, RPC_OBSERVE, RPC_SCREENSHOT, SCREENSHOT_TOPIC, VERSION, ActResult, Command, DeviceUnavailable, Screen


class LiveKitDevice:
    def __init__(self, room: rtc.Room, identity: str, timeout: float = 25.0) -> None:
        self.room, self.identity, self.timeout = room, identity, timeout
        self._picture: asyncio.Future[bytes] | None = None
        room.register_byte_stream_handler(SCREENSHOT_TOPIC, self._on_picture)

    def _on_picture(self, reader: rtc.ByteStreamReader, sender: str) -> None:
        async def read() -> None:
            data = b"".join([chunk async for chunk in reader])
            if self._picture and not self._picture.done():
                self._picture.set_result(data)
        asyncio.ensure_future(read())

    async def screenshot(self) -> bytes:
        """A JPEG of the phone screen. The device streams it back; the RPC only starts it."""
        self._picture = asyncio.get_running_loop().create_future()
        await self.room.local_participant.perform_rpc(
            destination_identity=self.identity, method=RPC_SCREENSHOT, payload="{}", response_timeout=self.timeout
        )
        return await asyncio.wait_for(self._picture, self.timeout)

    async def observe(self) -> Screen:
        try:
            raw = await self.room.local_participant.perform_rpc(
                destination_identity=self.identity, method=RPC_OBSERVE, payload="{}", response_timeout=self.timeout
            )
        except rtc.RpcError as exc:
            raise DeviceUnavailable(exc.message) from exc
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
