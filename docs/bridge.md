# Follow a Bridge task

A Bridge worker exposes an existing operation as a portable Relayna
service. Use the [v1.0 profile](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/README.md#bridge-status)
and the [collection 1.2.0 examples](https://github.com/Relayna/relayna-protocol/blob/v1.2.0/contracts/v1.0/examples/bridge-1.2.0.json)
for the public exchange. The examples are synthetic. Only the individual
requests, responses and messages go on the wire.

## Choose the interface

| Interface | What to check |
| --- | --- |
| Portable HTTP and SSE | Discover the registered SDK service and check caller access. SDK 1.19.0 emits Bridge updates on RabbitMQ with Redis and Spooltail without a Bridge marker. |
| Bridge discovery | Optional in collection 1.2.0. Require both `relayna.bridge.v1` and the top-level `bridge` descriptor for this additional signal. Leave unmarked services usable. [Discovery rules](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/README.md#discover-bridge-support) |
| Status WebSocket | Use an explicitly mounted, authorized SDK router. The server sends status and control messages only. [Subscription rules](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/README.md#status-over-websocket) |
| MCP Tasks | Discover the separate agent-facing server and poll as the owner. The worker's outbound MCP client supplies no agent endpoint. [Binding and eligibility](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/README.md#mcp-tasks-for-agents) |

The [SDK 1.19.0 examples](https://github.com/Relayna/relayna-sdk/blob/fe7d3b876ac7546eb392661de1efe6c91207b8c6/docs/bridge.md)
explain service setup. Protect each exposed interface independently.
Gateway 1.11.1's task aliases cover HTTP and SSE. Verify any extra proxy
mount separately. A consumer that ignores Bridge updates can still show
ordinary status, history and the terminal result.

## Resume the November report

In the `stream` example the Gateway registration is `reports`. Check
`GET /services/reports/relayna/capabilities`. For direct SDK access remove
the registration prefix. Use the advertised input form for the payload.
Send the following request once to `POST /services/reports/tasks` or
`POST /v1/tasks?service=reports`.

```json
{"task_id":"reports~nov","payload":{"month":"2026-11"}}
```

After the `202`, read `GET /services/reports/history/reports~nov`.
Suppose the connection drops after processing `update-z`.

| Reader | Resume with |
| --- | --- |
| History | `GET /v1/tasks/reports~nov/history?after=update-z` |
| SSE | `GET /v1/tasks/reports~nov/events` with `Last-Event-ID: update-z` |
| Separate SDK socket | `/ws/reports~nov?after=update-z` on the authorized WSS origin |

All three return the same remaining status events. Keep append order
even though `update-a` sorts before `update-z`. Sequence 1 supplied
`"November"`. Sequence 2 supplies `" report"`, including the space.
Append each fragment once. Ordinary conversational partials carry the
whole text and replace the preview. On a replay gap flag the timeline as
incomplete and fetch history without a cursor. A missing fragment can
make the preview unusable. The final event `done-b` still supplies the
authoritative `result.text` through `GET /v1/tasks/reports~nov`.

## Decide a shipment

The `effect` example describes two independent runs of the same scenario.
Never run both branches on one task. Use a new task ID per real operation.
Require explicit authorization before starting any external operation.

1. Read the current question and revision from `waiting`. Verify the
   specific operation and inputs through a trusted review surface.
2. Send `decision` to `POST /v1/tasks/shipping~order~42/interactions`.
   For the denial scenario start with `input.approved` set to false.
   Only an identical transport retry can reuse a decision ID on that task.
3. Match `received` to `feedback` by interaction ID. In either scenario
   the decision is applied and the revision advances from 0 to 1.
4. Follow the corresponding `approved` or `denied` events. Dispatch still
   leaves the task running. A denial ends with `failed` and
   `approval_denied`. Check the revision on every event.

SDK 1.19.0 lacks the revision on dispatch, completion and denial in these
flows. Require a corrected SDK for interactive effects. Do not synthesize
missing revisions in a client. For `outcome_unknown`, stop automatic retries
and reconcile the operation before considering a newly authorized task.
Never show raw upstream errors, private handles or credentials.

[Run the conformance checks](validation.md#validate-bridge-on-both-backends)
before relying on these paths in Gateway or Studio.
