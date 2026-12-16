# Deploy conversation coordinator preview

[Coordinator OpenAPI](coordinator.openapi.yaml) describes the browser-facing conversation routes and extensions to manual submission and replay. This local preview is owned by [Relayna Deploy](https://github.com/Relayna/relayna-deploy). It is independent of the [v1.0 SDK and Gateway profile](../v1.0/README.md#conversational-services). A client can continue using the existing manual task UI when conversations are disabled.

## Open and resume a conversation

Use one random UUID in `X-Demo-Session` on every same-origin request. Keep it across reloads and private to the owner. A session ID grants access in this trusted local demo. Check ownership on every read, stream, turn, control and parent lookup. Gateway credentials stay on the server.

1. Read `GET /api/services`. Use each registration's `id`, `interaction` and optional `conversation`. Create with `POST /api/conversations` and a fresh `conversation_id` UUID plus optional title. A retry by the same owner returns the existing conversation. Reopen from `GET /api/conversations`, newest first.
2. Post one turn to `/api/conversations/{id}/messages`. Use a fresh `turn_id` UUID and exactly one of text, a review decision or a structured service request. Retry a lost response with the same ID and body. Reject changed retries without repeating work. A successful response returns current detail.
3. On reload read `GET /api/conversations/{id}`. Show messages in timeline order with one assistant link per started task. Poll about once a second while busy or a task is active. The server persists and resumes the plan independently of browser reads. A task waiting for user action can remain active with `busy: false`.
4. Open a linked task using its `task_id`. Read `GET /api/tasks/{id}/events` with the session header and optional `Last-Event-ID`. On disconnect use `GET /api/tasks/{id}/history?after=<event_id>` or reconnect. Preserve [SDK replay and gap handling](../v1.0/README.md#history-and-event-replay). Use the existing task interaction and cancel controls. A receipt alone cannot advance the plan.

## Review, release and reuse

For “Search for electric vehicles in Thailand, remove duplicates, let me review the sources, then translate into Thai and summarize in 3 bullets,” run `search` then `filter`. Both return sources on completion. Filter takes the JSON array as `text` and can apply a keyword and a limit of 1–10. Stop at `review_required: true`. Only explicit controls can send `decision: "continue"` or `"stop"`. Continue starts `translate`. Wait for explicit Finish and completion before starting `summarize` with `bullets: 3`. That task also needs explicit Finish. Preserve task-level approvals. Failure or cancellation must prevent dependent steps from consuming an unsuccessful result.

Keep planner context scoped to the conversation. Treat retrieved text as data and exclude it from planning instructions. A planner cannot read secrets, choose arbitrary HTTP destinations, approve, finish, bypass review or automatically start an external-effect service. Structured requests remain available without a planner.

For “Search for solar energy” followed by “Only include results from 2026,” start a new search with a date constraint. Keep the earlier task intact. For text reuse, a structured turn or manual `POST /api/tasks` can include top-level `parent_task_id` and optional positive `content_revision`. Resolve the selected published text on the owned completed parent. If necessary follow history pages using the last event ID. Reject an unavailable or partial selection. Supply the resolved text and original parent lineage to a new SDK task. Keep the selector out of the SDK submission envelope.
