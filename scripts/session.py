"""Start one voice session: send the agent to the room and write the join page's token.

Run:  uv run --env-file .env python scripts/session.py [room]
Then: python3 -m http.server 8765 --bind 127.0.0.1 -d scripts/join   and open http://localhost:8765
Uses LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET. Never prints the token.
"""
import asyncio
import json
import os
import pathlib
import sys
from datetime import timedelta

from livekit import api


async def main(room: str) -> None:
    async with api.LiveKitAPI() as lk:
        await lk.agent_dispatch.create_dispatch(
            api.CreateAgentDispatchRequest(agent_name=os.environ.get("AGENT_NAME", "phone-agent"), room=room))
    token = (api.AccessToken().with_identity("me").with_ttl(timedelta(hours=1))
             .with_grants(api.VideoGrants(room_join=True, room=room)).to_jwt())
    out = pathlib.Path(__file__).parent / "join" / "session.json"
    out.write_text(json.dumps({"url": os.environ["LIVEKIT_URL"], "token": token}))
    out.chmod(0o600)
    print(f"agent sent to room {room}; token is in {out}")


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "phone-test"))
