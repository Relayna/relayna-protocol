"""Opt-in SDK probe. Run explicitly with disposable endpoints as in docs/validation.md."""

import asyncio
import json
import os
import socket
from secrets import token_urlsafe
from unittest.mock import AsyncMock
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from jsonschema import ValidationError
from redis.asyncio import Redis
from relayna.bridge import EffectBridge, RedisCheckpointStore, SSEBridge, status_websocket_router
from test_contracts import GATEWAY_URI, bridge_preview, check, check_portable_forms
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from deploy.smoke import parse_sse


@pytest.fixture(params=["rabbitmq_redis", "spooltail"])
def backend(request, monkeypatch):
    for key in ("AMQP_URL", "REDIS_URL", "SPOOLTAIL_TARGET", "SPOOLTAIL_WS_URL"):
        target = key if key.startswith("SPOOLTAIL_") else f"RELAYNA_{key}"
        monkeypatch.setenv(target, os.environ[f"RELAYNA_TEST_{key}"])
        monkeypatch.delenv(f"{target}_FILE", raising=False)
    return request.param


async def process(bridge):
    while not await bridge.service.run_once(bridge.handle):
        await asyncio.sleep(0.01)


@pytest.mark.asyncio
async def test_bridge_replay(backend):
    name = "reports-" + uuid4().hex
    task_id = name + "~nov"
    app = FastAPI()
    authorization = f"Bearer {token_urlsafe()}"

    async def require_access(request: Request):
        if (
            request.headers.get("authorization") != authorization
            or request.path_params.get("task_id", task_id) != task_id
        ):
            raise HTTPException(403)

    @app.get("/feed")
    async def feed(month: str):
        assert month == "2026-11"
        return Response(
            "event: delta\ndata: November\n\nevent: delta\ndata:  report\n\nevent: done\ndata:\n\n",
            media_type="text/event-stream",
        )

    async def authorize(socket, requested):
        return (
            requested == task_id
            and socket.headers.get("origin") == origin
            and socket.headers.get("authorization") == authorization
        )

    async with asyncio.timeout(30), Redis.from_url(os.environ["RELAYNA_TEST_REDIS_URL"]) as redis:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            address = f"127.0.0.1:{listener.getsockname()[1]}"
            origin = f"http://{address}"
            bridge = SSEBridge(
                name=name,
                backend=backend,
                side_effects="read_only",
                cancellation=True,
                descriptor={
                    "version": "1.0",
                    "title": "Monthly report",
                    "actions": [],
                    "input_schema": {
                        "type": "object",
                        "properties": {"month": {"type": "string"}},
                        "required": ["month"],
                    },
                },
                deployment="test",
                operation_version="1",
                checkpoints=RedisCheckpointStore(redis),
                url=origin + "/feed",
            )
            app.include_router(bridge.service.router(), dependencies=[Depends(require_access)])
            app.include_router(status_websocket_router(bridge.service, authorize=authorize))
            server = uvicorn.Server(uvicorn.Config(app, ws="websockets-sansio", log_level="warning"))
            async with bridge.service, bridge, asyncio.TaskGroup() as tasks:
                tasks.create_task(server.serve(sockets=[listener]))
                try:
                    while not server.started:
                        await asyncio.sleep(0.01)
                    async with httpx.AsyncClient(base_url=origin, trust_env=False) as client:
                        assert (await client.get("/relayna/capabilities")).status_code == 403
                        client.headers["Authorization"] = authorization
                        await exercise(client, bridge, backend, task_id, f"ws://{address}/ws/{task_id}", origin)
                finally:
                    server.should_exit = True


async def exercise(client, bridge, backend, task_id, url, origin):
    document = (await client.get("/relayna/capabilities")).raise_for_status().json()
    check(document, "schemas/service-capability.schema.json")
    check_portable_forms(document)
    assert document["service_profile"]["backend"] == backend
    request = {"task_id": task_id, "payload": {"month": "2026-11"}}
    check(request, "#/components/schemas/QualifiedSubmission", GATEWAY_URI)
    receipt = await client.post("/tasks", json=request)
    assert receipt.status_code == 202 and receipt.json() == {"task_id": task_id}
    await process(bridge)

    history = f"/history/{task_id}"
    page = (await client.get(history)).raise_for_status().json()
    check(page, "#/components/schemas/TaskHistory")
    first, second, last = page["events"]
    assert page["task_id"] == task_id and page["count"] == 3
    assert all(event["task_id"] == task_id for event in page["events"])
    assert [event["meta"]["bridge"]["sequence"] for event in (first, second)] == [1, 2]
    assert bridge_preview(page["events"]) == "November report"
    assert last["status"] == "completed" and last["result"]["text"] == "November report"
    latest = (await client.get(f"/status/{task_id}")).raise_for_status().json()
    check(latest, "#/components/schemas/TaskStatus")
    assert latest == {"task_id": task_id, "event": last}

    auth = {"Authorization": client.headers["Authorization"]}
    for target, headers, source in ((url, {}, origin), (url, auth, None), (url + "-other", auth, origin)):
        with pytest.raises(InvalidStatus) as denied:
            await connect(target, origin=source, additional_headers=headers, proxy=None)
        assert denied.value.response.status_code == 403
    cursor = first["event_id"]
    for after, expected in ((cursor, [second, last]), (last["event_id"], [])):
        resumed = (await client.get(history, params={"after": after})).raise_for_status().json()
        assert resumed == {"task_id": task_id, "count": len(expected), "events": expected}
        response = await client.get(f"/events/{task_id}", headers={"Last-Event-ID": after})
        frames = parse_sse(response.raise_for_status().text)
        assert frames == [("ready", None, {}), *(("status", e["event_id"], e) for e in expected)]
        assert await subscribe(url, origin, auth, after) == [{"event": kind, "data": data} for kind, _, data in frames]

    gone = await client.get(history, params={"after": "gone"})
    assert gone.status_code == 410
    gap = {"earliest_event_id": cursor}
    assert gone.json() == {"detail": gap}
    response = await client.get(f"/events/{task_id}", headers={"Last-Event-ID": "gone"})
    assert parse_sse(response.raise_for_status().text)[-1] == ("gap", None, gap)
    assert (await subscribe(url, origin, auth, "gone"))[-1] == {"event": "gap", "data": gap}
    # A gap resets replay. Sending the earliest retained ID would skip the first delta.
    rebuilt = (await client.get(history)).raise_for_status().json()
    assert rebuilt == page


async def subscribe(url, origin, auth, after):
    async with connect(
        url + "?" + urlencode({"after": after}), origin=origin, additional_headers=auth, proxy=None
    ) as socket:
        frames = [json.loads(message) async for message in socket]
        for frame in frames:
            check(frame, "schemas/status-websocket.schema.json")
        return frames


@pytest.mark.asyncio
@pytest.mark.parametrize("approved", [True, False])
async def test_effect_revisions(backend, approved):
    """Simulate a decision with an in-process application and no external operation."""
    dispatch = AsyncMock(return_value="Shipment scheduled")
    task = {"task_id": "shipping~order~42", "payload": {"order": "DEMO-42"}}

    async def allow(task_id, arguments):
        return task_id == task["task_id"] and arguments == task["payload"]

    async with asyncio.timeout(30), Redis.from_url(os.environ["RELAYNA_TEST_REDIS_URL"]) as redis:
        bridge = EffectBridge(
            name="shipping-" + uuid4().hex,
            backend=backend,
            deployment="test",
            operation_version="1",
            side_effects="external",
            checkpoints=RedisCheckpointStore(redis),
            authorize=allow,
            dispatch=dispatch,
            descriptor={
                "version": "1.0",
                "title": "Ship",
                "actions": [],
                "input_schema": {"type": "object", "properties": {"order": {"type": "string"}}, "required": ["order"]},
            },
            approval_prompt="Schedule this shipment?",
            approval_check_ms=50,
            authorize_interaction=AsyncMock(return_value=True),
        )
        app = FastAPI()
        app.include_router(bridge.service.router())
        async with (
            bridge.service,
            bridge,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
        ):
            caps = (await client.get("/relayna/capabilities")).raise_for_status().json()
            check(caps, "schemas/service-capability.schema.json")
            check_portable_forms(caps)
            assert caps["service_profile"]["side_effects"] == "external"
            assert (await client.post("/tasks", json=task)).status_code == 202
            await process(bridge)
            dispatch.assert_not_awaited()
            task_id = task["task_id"]
            waiting = (await client.get(f"/status/{task_id}")).raise_for_status().json()["event"]
            state = waiting["meta"]["interaction"]
            command = {
                "interaction_id": "review-1",
                "action": "approve",
                "question_id": state["question"]["id"],
                "expected_revision": state["revision"],
                "input": {"approved": approved},
            }
            check(command, "#/components/schemas/InteractionRequest")
            response = await client.post(f"/tasks/{task_id}/interactions", json=command)
            assert response.status_code == 202
            check(response.json(), "#/components/schemas/InteractionReceipt")
            await process(bridge)
            page = (await client.get(f"/history/{task_id}")).raise_for_status().json()
            check(page, "#/components/schemas/TaskHistory")
            assert dispatch.await_count == int(approved)
            events = page["events"]
            expected = ["running", "completed"] if approved else ["failed"]
            assert [e["status"] for e in events] == ["waiting_for_approval", "feedback", *expected]
            assert events[0] == waiting
            assert all(event["task_id"] == task_id for event in events)
            assert events[1]["meta"]["interaction"]["interaction_id"] == response.json()["interaction_id"]
            assert events[1]["meta"]["interaction"]["disposition"] == "applied"
            if approved:
                assert events[-1]["result"] == {"text": "Shipment scheduled"}
            else:
                assert events[-1]["meta"]["bridge"]["code"] == "approval_denied"

            missing = []
            for index, event in enumerate(events):
                try:
                    check(event, "#/components/schemas/InteractiveStatusEvent")
                except ValidationError as error:
                    assert list(error.path) == ["meta"] and error.validator == "required"
                    assert error.validator_value == ["interaction"] and "interaction" not in event["meta"]
                    missing.append(event["status"])
                else:
                    assert event["meta"]["interaction"]["revision"] == (0 if index == 0 else 1)
            if caps["relayna_version"] == "1.19.0" and missing == expected:
                pytest.xfail(f"SDK 1.19.0 omitted interaction revisions on {missing}")
            assert not missing
