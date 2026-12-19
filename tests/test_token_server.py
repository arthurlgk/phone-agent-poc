import json

import pytest
from aiohttp.test_utils import TestClient, TestServer
from livekit import api

from phone_agent.token_server import MAX_PER_MINUTE, make_app

pytestmark = pytest.mark.asyncio
CODE = "test-code-" + "x" * 20


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("LIVEKIT_URL", "wss://example.invalid")
    monkeypatch.setenv("LIVEKIT_API_KEY", "devkey")
    monkeypatch.setenv("LIVEKIT_API_SECRET", "s" * 32)


async def test_code_gets_a_token_for_one_new_room():
    async with TestClient(TestServer(make_app(CODE))) as c:
        a, b = [await (await c.post("/session", headers={"Authorization": f"Bearer {CODE}"})).json() for _ in "ab"]
    claims = api.TokenVerifier("devkey", "s" * 32).verify(a["token"])
    assert a["room"] != b["room"] and claims.video.room == a["room"] and claims.identity == "phone"
    job = claims.room_config.agents[0]
    assert job.agent_name == "phone-agent" and json.loads(job.metadata) == {"phone": "phone", "user": "phone"}
    assert "s" * 32 not in json.dumps(a)


async def test_wrong_code_and_too_many_tries():
    async with TestClient(TestServer(make_app(CODE))) as c:
        assert (await c.post("/session")).status == 401
        for _ in range(MAX_PER_MINUTE - 1):
            assert (await c.post("/session", headers={"Authorization": "Bearer no"})).status == 401
        assert (await c.post("/session", headers={"Authorization": f"Bearer {CODE}"})).status == 429


async def test_short_code_is_refused():
    with pytest.raises(SystemExit):
        make_app("")
