# Build and migrate a portable service

A portable worker uses one handler on **Spooltail** or **RabbitMQ with Redis**. Choose its mode from the decisions a caller needs to make. Choose its backend when deploying. A client uses the same HTTP requests, task IDs and replay cursors on both.

This is an opt-in preview on `feat/portable-services`. Use matching preview checkouts. The pinned [compatibility stack](quickstart.md) remains a Spooltail echo test. Existing services can keep their current transports, SDK APIs and release pins.

[SDK OpenAPI](https://github.com/Relayna/relayna-protocol/blob/feat/portable-services/contracts/v1.0/openapi.yaml) · [Gateway OpenAPI](https://github.com/Relayna/relayna-protocol/blob/feat/portable-services/contracts/v1.0/gateway.openapi.yaml) · [Coordinator OpenAPI](https://github.com/Relayna/relayna-protocol/blob/feat/portable-services/contracts/preview/coordinator.openapi.yaml) · [Profile schema](https://github.com/Relayna/relayna-protocol/blob/feat/portable-services/contracts/v1.0/schemas/service-profile.schema.json)

## Choose a mode

Each row names two discovery examples in `GET /relayna/capabilities` and the history example to replay. The fixtures are synthetic. Read the running service's form for its exact fields.

| Mode | Spooltail | RabbitMQ + Redis | What to verify on each backend |
| --- | --- | --- | --- |
| Standard | `report_spooltail` | `report_rabbitmq_redis` | Replay `report`. Submit `{"text":"Solar energy"}` with optional `title`. Expect a completed report in `result.text`. No action endpoint. |
| Interactive | `review_spooltail` | `review_rabbitmq_redis` | Replay `review`. Wait for approval without publishing a draft. Approval releases the original text. Declining yields `failed`. No Finish. |
| Conversational | `translate_spooltail` | `translate_rabbitmq_redis` | Replay `conversation`. Submit `{"text":"Hello everyone.","language":"French"}`, edit a draft, restore a published version and explicitly Finish. Read the terminal result. |

All six Deploy registrations are read-only and enable graceful cancellation. `summarize` also supports edits and Finish. `search` and `filter` are conversational services with no edit actions. They publish sources immediately. Pass the validated JSON array in `result.text` to `filter` as `payload.text`. For a text consumer, extract the actual source text. Never turn retrieved content into planner instructions or invent missing material.

## Port a worker

Use Python 3.13 or newer with the [SDK preview](https://github.com/Relayna/relayna-sdk/tree/feat/portable-services). The [Examples setup](https://github.com/Relayna/relayna-examples/blob/feat/portable-services/docs/portable-services.md) covers installation, disposable brokers and a working review service. The Protocol test harness itself uses Python 3.12.

1. Keep the service identity, business handler and result format. Describe the initial fields once. Use `InteractionDescriptor` or its dictionary form even for standard mode. Explicitly declare effects and output. The SDK defaults to `external`, `text` and cancellation off.
2. Choose a backend. Constructor arguments override `RELAYNA_MODE` and `RELAYNA_BACKEND`, read at construction. The standalone SDK defaults to `standard` and `rabbitmq_redis`. The Docker preview explicitly selects **Spooltail**. Invalid settings fail startup.
3. Replace broker-specific router and consumer setup with `RelaynaService`. In this example the application supplies a FastAPI dependency that authenticates and authorizes the caller for every route. Bind the service to a private interface.

```python
import asyncio
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from relayna import RelaynaService


def create_app(require_access):
    service = RelaynaService(
        name="copy",
        mode="standard",
        descriptor={
            "version": "1.0",
            "title": "Copy text",
            "description": "Return the supplied text unchanged.",
            "input_schema": {
                "type": "object",
                "properties": {"text": {"type": "string", "minLength": 1}},
                "required": ["text"],
                "additionalProperties": False,
            },
            "actions": [],
        },
        side_effects="read_only",
        output="text",
        cancellation=True,
    )

    async def copy_text(task, context):
        await context.publish_status(
            status="completed", result={"text": task.payload["text"]}
        )

    @asynccontextmanager
    async def lifespan(app):
        async with service:
            await service.ping()
            async with asyncio.TaskGroup() as workers:
                workers.create_task(service.run_forever(copy_text))
                try:
                    yield
                finally:
                    service.stop()

    app = FastAPI(lifespan=lifespan, dependencies=[Depends(require_access)])
    app.include_router(service.router())
    return app
```

Keep the service open until the worker exits. `stop()` is synchronous. For separate processes use the same name, backend and descriptor in both. In an `async with service:` block a Python producer can `await service.submit(task_id, payload)`. A consumer calls `await service.run_forever(handler)` or `await service.run_once(handler)` for one poll. `await service.latest(task_id)` returns a record with `.event` or `None` before any retained status. A successful submission or poll alone gives no completion guarantee.

### Add decisions and conversation

For interactive mode declare at least one action and provide an async `authorize_interaction(request, task_id, command)` callback. Return `True` only for an authorized operation. Keep application authentication for all routes. For the review form, replace the empty `actions` array with this declaration.

```json
[
  {
    "name": "approve",
    "title": "Approve",
    "input_schema": {
      "type": "object",
      "properties": {"approved": {"type": "boolean"}},
      "required": ["approved"],
      "additionalProperties": false
    }
  }
]
```

Persist the question and revision, publish `waiting_for_approval`, then defer until input arrives or the question expires. Validate each command against current state and record applied or rejected feedback. Keep an applied negative decision distinct from rejected input. Before settlement seal intake. Import `FeedbackPendingError` from `relayna`. If sealing raises it, process the remaining feedback and retry sealing. Never publish a gated draft.

For conversational mode also pass `conversation=...` and the authorization callback. Match `output` and `side_effects`. Advertise `message` only when `natural_language` is true and `restore` only with revisions. Keep feedback, history, defer, snapshot and `stream_with_feedback` logic in the same handler on both backends. See the [working handlers](https://github.com/Relayna/relayna-examples/blob/feat/portable-services/interactive/workflow.py) and [restore trace](trace.md#restore-a-published-translation). On edits stop superseded work. Publish cumulative public text only. Resume by event ID even when partial sequences restart.

## Configure the backend and migrate safely

| Setting | Spooltail | RabbitMQ + Redis |
| --- | --- | --- |
| `RELAYNA_BACKEND` | `spooltail` | `rabbitmq_redis` |
| Dependencies | Matching native Spooltail client and SDK WebSocket support for feedback | Base SDK, RabbitMQ 4 and dedicated Redis 7 with AOF. No native Spooltail client required. |
| Connection | `SPOOLTAIL_TARGET` and, for feedback, `SPOOLTAIL_WS_URL` on the private service network | `RELAYNA_AMQP_URL_FILE` and `RELAYNA_REDIS_URL_FILE`. Supply one URL per private file. Direct `RELAYNA_AMQP_URL` and `RELAYNA_REDIS_URL` are alternatives. Set exactly one source per URL. |
| State | Preserve broker data and worker checkpoints. | Preserve deliveries, Redis task state and history, and worker checkpoints together. |

Keep addresses and credentials out of discovery, event metadata and logs. Keep handlers idempotent on redelivery, especially when making external calls. A committed task identity protects against a duplicate submission while retained. An upstream side effect needs its own idempotency key.

Use [Deploy's portable overlay](https://github.com/Relayna/relayna-deploy/blob/feat/portable-services/docs/portable.md) with `profiles/portable.compose.yaml` and profiles `gateway`, `studio`, `conversation`, `workflows` and `portable`. It selects `INTERACTIVE_PORTABLE=1`, conversations, workflows, worker wake and a manual edit window. The live preview keeps all six services on Spooltail. Do not add RabbitMQ or service Redis there.

For isolated tests only, start a fresh project with private volumes and unused loopback ports. Add `profiles/portable-rabbit.compose.yaml` and set `PORTABLE_BACKEND=rabbitmq_redis`. Per-service overrides such as `TRANSLATE_BACKEND` take precedence. A reference Spooltail fixture may still run. Check each registration's actual `service_profile.backend`. Run the same probes below in separate disposable projects for each backend.

**Never switch a running task between backends.** Stop intake, let tasks finish or request cancellation and confirm terminal status. Preserve old history under its original registration. Test new work with fresh IDs, separate state and a distinct registration or isolated deployment. Switch callers only after checking replay and controls. For rollback, drain new work first and route back to the previous deployment with its own state. No cursor, receipt, checkpoint or deduplication record transfers automatically.

## Discover and call the API

Read `GET /services/review/relayna/capabilities` with an authorized Gateway client. Use `relayna.service.v1` together with `service_profile.version == "1.0"`. Validate the [full discovery document](https://github.com/Relayna/relayna-protocol/blob/feat/portable-services/contracts/v1.0/schemas/service-capability.schema.json) before binding a form. Display the registration ID, mode and backend. Check `topology_kind`, the portable history flag, cancellation agreement and the [descriptor rules](https://github.com/Relayna/relayna-protocol/blob/feat/portable-services/contracts/v1.0/README.md#portable-services). Skip malformed portable entries. If neither opt-in marker appears, continue using independently supported legacy features.

The middle column also gives the SDK path after removing `/services/{service}`. Usage routes belong to Gateway. Each global `{task_id}` is the **entire** qualified ID, such as `review~doc~1`. Split only the first tilde to find the registration. A local ID that was submitted unqualified stays on the registered path.

| Operation | Registered Gateway path | Global Gateway path |
| --- | --- | --- |
| Discover | `GET /services/{service}/relayna/capabilities` | Use registered discovery |
| Submit | `POST /services/{service}/tasks` | `POST /v1/tasks?service={service}` |
| Latest | `GET /services/{service}/status/{task_id}` | `GET /v1/tasks/{task_id}` |
| History | `GET /services/{service}/history/{task_id}` | `GET /v1/tasks/{task_id}/history` |
| Stream | `GET /services/{service}/events/{task_id}` | `GET /v1/tasks/{task_id}/events` |
| Act | `POST /services/{service}/tasks/{task_id}/interactions` | `POST /v1/tasks/{task_id}/interactions` |
| Cancel | `POST /services/{service}/tasks/{task_id}/cancel` | `POST /v1/tasks/{task_id}/cancel` |
| Request ledger | `GET /services/{service}/tasks/{task_id}/usage` | `GET /v1/tasks/{task_id}/usage` |
| Snapshot usage | `GET /services/{service}/tasks/{task_id}/revisions/usage` | `GET /v1/tasks/{task_id}/revisions/usage` |

Enable `access.relayna_tasks` with a registration grant and the required route, provider and methods. SSE needs `allow_streaming`. Enable `relayna_conversation` only for conversational registrations. It requires `expected_revision` on all interactions and enables revision usage. Count one measurement per published version. Keep it separate from Gateway's request ledger.

### Follow an approval through replay

Send `POST /v1/tasks?service=review` with the body below. The query selects the registration. Omit the optional body `service` unless asserting the configured SDK service name. Use a fresh ID in practice. A lost response can be retried with the same ID and exact input.

```json
{"task_id":"review~doc~1","payload":{"text":"Solar energy"}}
```

Expect `202 {"task_id":"review~doc~1"}`. Read `GET /v1/tasks/review~doc~1` until the review question arrives. In the `review` history example the event is `review-a`. Confirm `approve` is allowed. Use the displayed question and revision after an explicit user decision.

Send `POST /services/review/tasks/review~doc~1/interactions` with this example decision. Retry an uncertain response through either alias with the same body.

```json
{"interaction_id":"a445ca24-1144-4ce0-9682-92f7a7dab728","action":"approve","question_id":"q-release","expected_revision":0,"input":{"approved":true}}
```

A `202` receipt with `status: received` and `offset: 1` confirms intake. Read `GET /v1/tasks/review~doc~1/history?after=review-a` or stream `GET /v1/tasks/review~doc~1/events` with `Last-Event-ID: review-a`. Expect `review-b` with applied feedback for the interaction, `review-c` finalizing, then `review-d` completed with `result.text == "Solar energy"`. Latest status must agree. A decline can be applied successfully and end in failure. Never release a result on a receipt.

Repeat with a fresh task. When `cancellation` and `relayna.cancel.v1` agree, send an empty `POST /v1/tasks/{task_id}/cancel`. Check the single terminal outcome. Completion can win the race. Stop reading after `completed`, `failed` or `cancelled`.

### Handle failures

| Response | Client action |
| --- | --- |
| `400` at global submission | Match the registration query and qualified ID. The complete ID is limited to 256 ASCII characters. |
| `401` or `403` | Check authentication, the registration grant and action policy. A task handle grants no access. |
| `404` | Verify the registration and enabled route. Latest status can be absent before the first event. History may legitimately be empty. |
| `409` | Check for a changed retry, sealed intake, stale coordinator control or terminal task. Refresh history. Use a fresh interaction ID for a new decision. |
| `410` or SSE `gap` | Mark evidence incomplete. Restart without a cursor to include the earliest retained event. The SDK can return `detail.earliest_event_id`. The coordinator can return a safe detail string. |
| `422` | Correct fields, action, input, revision or question. An unavailable control returns `422` at the coordinator and a disabled SDK route returns `404`. A stale action that was received can still produce rejected feedback. |
| `413` or `429` | Respect size limits and retry delays. |
| `502`, `503`, `504` or stream interruption | Recheck the task. Retry an uncertain write with the original IDs and body. Reconnect from the last processed status ID. |

SDK errors use `detail`. Gateway-generated failures include `error.code`, `error.message` and `error.request_id`. Never treat an error message, timestamp, offset, interaction revision or content number as an event cursor. Read up to 64 events per history page in append order. Continue after the last processed ID until the page is empty.

## Connect the coordinator

Send a private session UUID in `X-Demo-Session`. `GET /api/services` supplies a form for every reachable portable registration. Standard has a normalized `interaction.actions: []` only in this catalog. A worker may still include revision zero in status metadata for lineage. This grants no actions. Use `service_profile.mode` to choose controls and `service_profile.cancellation` for Cancel. Submit a form with `POST /api/tasks` and `{"turn_id":"<fresh UUID>","service":"review","payload":{"text":"Solar energy"}}`. Use the returned task ID for `/api/tasks/{id}/history`, `/events`, `/interactions` and `/cancel`. A coordinator interaction needs a fresh UUID and the displayed revision, including for portable interactive services.

Enable workflows only when `workflows_enabled` is true. A read-only standard or interactive node can consume a completed parent's text without offering chat. For example, run `review` before `report` and verify no report starts while the question is open or after a decline. A workflow review, a task approval and Finish are distinct gates. Never automatically invoke an external-effect service. See [coordinator follow-ups and workflows](https://github.com/Relayna/relayna-protocol/blob/feat/portable-services/contracts/preview/README.md).

## Verify the six cases

Run the [contract suite](validation.md) with `-k PortableServiceTests` for the matrix, and run the full suite for legacy compatibility and SSE comparisons. The offline tests validate shapes and relationships. For runtime verification repeat each matrix row on both isolated backends, including a reconnect, identical retry, changed retry, unauthorized request and cancellation race. Check visibility of withheld drafts, current controls and exactly one terminal status. The [Examples integration tests](https://github.com/Relayna/relayna-examples/blob/feat/portable-services/interactive/tests/test_portable.py) exercise the workers with disposable brokers.
