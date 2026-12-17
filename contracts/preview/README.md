# Deploy conversation coordinator preview

[Coordinator OpenAPI](coordinator.openapi.yaml) describes the browser-facing conversation routes and extensions to manual submission and replay. This local preview is owned by [Relayna Deploy](https://github.com/Relayna/relayna-deploy). It is independent of the [v1.0 SDK and Gateway profile](../v1.0/README.md#conversational-services). A client can continue using the existing manual task UI when conversations are disabled.

## Use portable registrations

The [portable extension](../v1.0/README.md#portable-services) also works with the manual task API. When `GET /api/services` includes `service_profile`, preserve that object and show the mode and backend. The coordinator validates the SDK flag pairs, topology, forms and effects before exposing the entry. It normalizes `version`, `title`, `description` and `input_schema` into the existing `interaction` form. For standard mode only this catalog form supplies `actions: []`. It enables no actions. Only conversational services include `conversation`. Legacy catalog entries keep their original shape.

1. Submit `{"turn_id":"bd1a2530-371f-40a5-963b-48950ed38872","service":"review","payload":{"text":"Solar energy"}}` to `POST /api/tasks`. Keep the returned task ID. List the session's recently accepted tasks with `GET /api/tasks`.
2. Follow `GET /api/tasks/{id}/events` or `GET /api/tasks/{id}/history`. After a history `410` restart without a cursor. The coordinator can replace the upstream gap object with a safe string.
3. Send an explicit action to `POST /api/tasks/{id}/interactions` with a UUID `interaction_id`. Apply `PortableInstruction` for portable services. Include `expected_revision` even on interactive tasks here. Check the current allowed action and supply the current question ID for approval or answer. The coordinator can reject a stale control with `409` before a receipt. Workers check again at application. See the [approval trace](../../docs/portable-services.md#follow-an-approval-through-replay).
4. Offer an empty `POST /api/tasks/{id}/cancel` only when cancellation is enabled. An unsupported coordinator control returns `422`. An unknown or unowned task returns `404`. Require a terminal event before consuming output.

A portable read-only registration can participate in a graph or follow-up without a conversation descriptor. Use its declared output and effects internally. Never synthesize client actions, chat support or approval. For a completed standard parent without an interaction revision, use `parent_revision: 0` for lineage. A new child gets a new task ID. A public snapshot selector is meaningful only on a service publishing snapshots.

For an explicit workflow, submit this turn when workflows are enabled. Start the report only after approval **and** successful completion. A decline blocks the report. Never substitute a conversation Continue or a planner response for approval.

```json
{
  "turn_id": "f8989283-566d-417e-a015-e4c565af569b",
  "workflow": {
    "nodes": [
      {"id":"check","service":"review","payload":{"text":"Solar energy"}},
      {"id":"document","service":"report","payload":{},"depends_on":["check"]}
    ]
  }
}
```

## Open and resume a conversation

Use one random UUID in `X-Demo-Session` on every same-origin request. Keep it across reloads and private to the owner. A session ID grants access in this trusted local demo. Check ownership on every read, stream, turn, control and parent lookup. Gateway credentials stay on the server.

1. Read `GET /api/services`. Use each registration's `id`, `interaction` and optional `conversation`. Create with `POST /api/conversations` and a fresh `conversation_id` UUID plus optional title. A retry by the same owner returns the existing conversation. Reopen from `GET /api/conversations`, newest first.
2. Post one turn to `/api/conversations/{id}/messages`. Use a fresh `turn_id` UUID and exactly one of text, a decision, a structured service request, a workflow or a rerun. Retry a lost response with the same ID and body. Reject changed retries without repeating work. A successful response returns current detail.
3. On reload read `GET /api/conversations/{id}`. Show messages in timeline order with one assistant link per started task. Subscribe to [conversation changes](#follow-conversation-changes) when available. The server persists and resumes the plan independently of browser reads. A task waiting for user action can remain active with `busy: false`.
4. Open a linked task using its `task_id`. Read `GET /api/tasks/{id}/events` with the session header and optional `Last-Event-ID`. On disconnect use `GET /api/tasks/{id}/history?after=<event_id>` or reconnect. Preserve [SDK replay and gap handling](../v1.0/README.md#history-and-event-replay). Use the existing task interaction and cancel controls. A receipt alone cannot advance the plan.

## Follow conversation changes

Send `GET /api/conversations/{id}/events` with the same session header. Each default SSE message carries the full detail JSON in `data`, initially and whenever it changes. Replace the view, ignore keepalive comments and reconnect for the latest state. There is no conversation cursor. Use the linked task stream for partials, feedback and replay. Older clients can still poll conversation detail while busy or active.

After the configured idle interval (`CONVERSATION_IDLE_SECONDS`, default 1800), detail can show `expired: true`. Accepted user turns and interactions on current tasks count as activity. Reads and reconnects do not extend the interval. Expiry suspends scheduling and watching while preserving existing tasks, history and gates. Work already submitted can still finish. Send a fresh turn with `decision: "resume"` to refresh task states and resume scheduling. An expired conversation also accepts `cancel_workflow` for a running graph. A task-level resume or an expired question is a separate concern.

## Run a workflow

Offer workflows only when `GET /api/services` returns `workflows_enabled: true` (Deploy's `INTERACTIVE_WORKFLOWS=1`). The flag is independent of `planner_enabled`. With no model, “Search for solar energy and wind energy in parallel, then summarize both in 3 bullets” can produce the same plan as this structured turn.

```json
{
  "turn_id": "e214efce-6888-493a-896b-dfc88e3d2212",
  "workflow": {
    "nodes": [
      {"id":"solar","service":"search","payload":{"query":"solar energy"}},
      {"id":"wind","service":"search","payload":{"query":"wind energy"}},
      {"id":"summary","service":"summarize","payload":{"bullets":3},"depends_on":["solar","wind"]}
    ]
  }
}
```

Validate all 1–12 nodes before starting work. Use unique, case-sensitive IDs matching `[A-Za-z][A-Za-z0-9_-]{0,47}`. Dependencies default to an empty list. Reject duplicate edges, missing nodes, self-dependencies and cycles regardless of declaration order. Resolve service IDs from authorized discovery. Only automatic, `read_only` services are eligible. Exclude `clarify` and external-effect services. A newly registered text service such as `report` uses the same rules.

Run ready roots independently. For a dependent node, omit `text` and require a compatible string input. Never supply parent lineage in the workflow payload. Wait for **all** current parents to complete successfully. Resolve their published outputs in `depends_on` order, join text with blank lines or combine validated source arrays for source processing, and validate the resulting payload against the advertised schema. Keep that input out of planner instructions. A draft, partial or accepted Finish request cannot release a dependency. Require explicit task approval and Finish wherever offered.

Detail includes `workflow.status` and the current `nodes`. A node starts at generation 1, becomes `running` when launched and gets a task ID. A running node may be waiting for user action. Use each node's link even when `active_task_id` selects just one. Unstarted nodes are `pending`. A failed or cancelled node cancels its descendants while independent branches can continue. The graph remains `running` while work is outstanding, then reports `completed`, `failed` or `cancelled`.

## Replace a branch or cancel the graph

Send this turn to change the solar query while the summary draft is open.

```json
{"turn_id":"47b75893-807b-4646-aa04-a2e2c59c2169","rerun":{"node_id":"solar","payload":{"query":"rooftop solar"}}}
```

Replace the named node's entire payload and revalidate the graph. Keep its service and edges. Rerun an unsuccessful dependency before its child. Invalidate the target and **all transitive descendants** once each, cancel their in-flight tasks and increment their generations. Ignore stale completions. Keep old links and results in history. Automatically start newly ready nodes with fresh task IDs and apply the same gates again. A rerun of a dependent also omits `text`.

The [conversation SSE example](coordinator.openapi.yaml) shows `solar` moving to generation 2, `wind` retaining its completed generation 1 result and `summary` returning to pending at generation 2 without a task ID. Only the new solar result can join the existing wind result.

To stop the entire running graph, send a new turn with `decision: "cancel_workflow"`. Prevent pending launches and request cancellation of all active tasks, including downstream work. Preserve earlier results and use task history to resolve races with completion. A late result cannot restart a cancelled branch.

## Review, release and reuse

For “Search for electric vehicles in Thailand, remove duplicates, let me review the sources, then translate into Thai and summarize in 3 bullets,” run `search` then `filter`. Both return sources on completion. Filter takes the JSON array as `text` and can apply a keyword and a limit of 1–10. Stop at `review_required: true`. Only explicit controls can send `decision: "continue"` or `"stop"`. Continue starts `translate`. Wait for explicit Finish and completion before starting `summarize` with `bullets: 3`. That task also needs explicit Finish. Preserve task-level approvals. Failure or cancellation must prevent dependent steps from consuming an unsuccessful result.

Keep planner context scoped to the conversation. Treat retrieved text as data and exclude it from planning instructions. A planner cannot read secrets, choose arbitrary HTTP destinations, approve, finish, bypass review or automatically start an external-effect service. Structured requests remain available without a planner.

For “Search for solar energy” followed by “Only include results from 2026,” start a new search with a date constraint. Keep the earlier task intact. For text reuse, a structured turn or manual `POST /api/tasks` can include top-level `parent_task_id` and optional positive `content_revision`. Resolve the selected published text on the owned completed parent. If necessary follow history pages using the last event ID. Reject an unavailable or partial selection. Supply the resolved text and original parent lineage to a new SDK task. Keep the selector out of the SDK submission envelope.
