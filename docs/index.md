# Relayna Protocol

[Collection 1.2.0](components.md#download-the-contracts) adds optional [Bridge support](bridge.md). Follow a streamed report, resume after a disconnect and check an approval decision.

Use the **v1.0 single-task profile** to submit a task once, follow its status across worker attempts and recover the result after a disconnect. The pinned deployment uses a Spooltail-backed SDK service. The optional [portable services profile](portable-services.md) supports standard, interactive and conversational workers on Spooltail or RabbitMQ with Redis.

[Validate the examples locally](validation.md) · [Trace task-42](trace.md) · [Check version compatibility](components.md)

[![The SDK publishes task-42. One worker attempt emits processing and completed. Resuming after status-r9 returns status-h3 and the doubled result.](architecture.svg)](architecture.svg)

*The client can lose its connection after the first status and recover the next event by ID. The publication acknowledgment alone says nothing about the result.*

## Choose a deployment profile

These [Relayna deployment profiles](https://github.com/Relayna/relayna/blob/main/docs/deployment-profiles.md) add components to the same task flow. For the current installers use [Relayna Deploy](https://github.com/Relayna/relayna-deploy). For client and worker code see [Relayna Examples](https://github.com/Relayna/relayna-examples).

| Profile | Add to the previous profile | What to verify |
| --- | --- | --- |
| Developer | [SDK](https://github.com/Relayna/relayna-sdk/blob/main/docs/spooltail.md) and [Spooltail](https://github.com/Relayna/relayna-spooltail) | The SDK publishes and runs the handler. Spooltail retains work, leases, status and results. Read the final event through the SDK. |
| Observable agents | [Studio](https://github.com/Relayna/relayna-studio) | Studio discovers the SDK service and reads its history. Compare the terminal event with SDK status. |
| Governed platform | [Gateway](https://github.com/Relayna/relayna-gateway/blob/main/docs/relayna-task-services.md) | Gateway enforces the caller's grant, forwards registered task routes and serves its own usage ledger. Check access under the correct registration. |
| Secure autonomous agents | [Cell](https://github.com/Relayna/relayna-cell) | Cell isolates execution and records audit evidence. Follow a trusted Cell ID from the SDK attempt when available. |

The [bundled compatibility stack](quickstart.md) has separate core and Studio options. Its core already includes Gateway. Both options run a native echo handler by default.

## Find the contract to implement

Use the [wire specification](https://github.com/Relayna/relayna-protocol/tree/main/contracts/v1.0) for lifecycle rules. Keep the entire `contracts/v1.0/` directory together so relative schema references resolve. Links here follow main. Pin a commit for a reproducible integration.

| Boundary | Source under `contracts/v1.0/` |
| --- | --- |
| [Bridge updates and optional bindings](bridge.md) | [bridge.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/bridge.schema.json) and [status-websocket.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/status-websocket.schema.json) |
| SDK routes, HTTP responses and server-sent events | [openapi.yaml](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/openapi.yaml) and [sdk-http.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/sdk-http.schema.json) |
| Submission, canonical work and status | [task-envelope.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/task-envelope.schema.json) and [status-event.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/status-event.schema.json) |
| Discovery, broker counters and Cell inference | [service-capability.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/service-capability.schema.json) and [observations.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/observations.schema.json) |
| [Interactive tasks](trace.md#follow-an-interactive-task) | [interaction.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/interaction.schema.json) and [lifecycle rules](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/README.md#interactive-tasks) |
| Gateway discovery, interactions and usage | [gateway.openapi.yaml](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/gateway.openapi.yaml) and [task-usage.schema.json](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/task-usage.schema.json) |

[Spooltail owns the native Protobuf service](https://github.com/Relayna/relayna-spooltail/blob/272f9c694b3513df1e1a028066af2ad650b87a35/proto/spooltail/v1/spooltail.proto). Work and status offsets and lease generations stay inside the adapter. Use the SDK's status event IDs as replay cursors, even when an interaction receipt includes an offset.
