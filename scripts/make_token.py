"""Print a LiveKit join token for you (the user), to join the room from the LiveKit Agents Playground.

Usage: python scripts/make_token.py --room phone-test --identity me
"""
import argparse
import os

from livekit import api

p = argparse.ArgumentParser()
p.add_argument("--room", default="phone-test")
p.add_argument("--identity", default="me")
a = p.parse_args()
grants = api.VideoGrants(room_join=True, room=a.room)
token = api.AccessToken(os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"]).with_identity(a.identity)
token = token.with_grants(grants).with_room_config(
    api.RoomConfiguration(agents=[api.RoomAgentDispatch(agent_name=os.environ.get("AGENT_NAME", "phone-agent"))]))
print(token.to_jwt())
