# Relayna Protocol v1.0

This profile covers a single task on a trusted same-machine deployment. Gateway authorizes the caller and applies its existing forwarding policy. The SDK service validates and publishes work, and its worker runs the handler and reports the outcome. The pinned fixture uses Spooltail for durable work delivery, status history and results. The optional [portable profile](#portable-services) supports Spooltail and RabbitMQ with Redis. Studio reads that history through the SDK service. Optional Cell execution has its own isolation and audit records.

[Collection 1.2.0](../../CHANGELOG.md) adds optional [Bridge support](#discover-bridge-support). The task and status envelopes keep `spec_version: "1.0"`.

## Wire contracts

- [TaskEnvelope](schemas/task-envelope.schema.json) carries the task ID, object payload, creation time, optional routing and correlation labels, and `spec_version: "1.0"`.
- [StatusEventEnvelope](schemas/status-event.schema.json) carries the task ID, event ID, status, event time, optional metadata and object result, and `spec_version: "1.0"`. The schema includes examples with and without execution details.
- [SDK service OpenAPI](openapi.yaml) describes submission, interactions, cancellation, replay, and discovery. [HTTP schemas](schemas/sdk-http.schema.json) define response bodies and SSE frame data.
- [Interaction schemas](schemas/interaction.schema.json) define the optional [interactive tasks](#interactive-tasks) profile, including form descriptions, action requests, receipts and metadata.
- [Gateway OpenAPI](gateway.openapi.yaml) describes authorized discovery, interactions and task-scoped usage. [Observation schemas](schemas/observations.schema.json) cover SDK broker health and Cell inference summaries.

Timestamps are RFC 3339 date-times with a time zone. Canonical producers omit unset optional fields. Readers tolerate additive fields in transport envelopes and status or history responses. v1.0 extensions must be optional and safe for older readers to ignore. A new required field, changed field meaning, or changed replay behavior requires a separately versioned contract. This profile leaves the existing RabbitMQ and Redis contracts, alias configuration, and query-based `GET /history` API in place. It uses the [SDK adapter from PR #146](https://github.com/sarattha/relayna/tree/b2962ad7febf63fc8d164cf2665d19a628dd47a6/src/relayna/spooltail) as the envelope baseline.

## Portable services

The [service profile](schemas/service-profile.schema.json) is an optional v1.0 discovery extension. It adds no required field to an existing task, status, receipt or legacy capability document. Use the [migration guide](../../docs/portable-services.md) for the six example combinations, worker setup, Gateway paths and deployment checks.

### Select a profile

Read [service capabilities](schemas/service-capability.schema.json) at `GET /relayna/capabilities`. Through Gateway use `GET /services/{service}/relayna/capabilities`. A portable producer must supply both `relayna.service.v1` in `feature_flags` and a top-level `service_profile`. When neither is present, keep the existing discovery behavior for that service. Reject a partial, inconsistent or unsupported opt-in. Ignore unrelated additive flags.

The profile is a closed object. Require all nine fields. Keep connection URLs, credentials, raw inputs and private state out of discovery.

| Fields | Requirements |
| --- | --- |
| `version`, `backend`, `mode` | Use `"1.0"` and one of `spooltail` or `rabbitmq_redis` matching `topology_kind`. Select one mode below. |
| `title`, `description`, `input_schema` | Display strings and a flat object schema for business inputs. Use the registration ID for routing. |
| `side_effects`, `output` | Use `read_only` or `external`, and `text` or `sources`. Only read-only services can start automatically. A completed public result carries `result.text`. For sources apply the [source result rules](#reconstruct-output). |
| `cancellation` | Boolean. Advertise `relayna.cancel.v1` exactly when true. Use [graceful cancellation](#cancellation) without a request body. |

Every portable service advertises `relayna.task_history.v1` and supports submission, latest status, [task history and SSE](#history-and-event-replay). Spooltail producers preserve `spooltail.task_history.v1`, `spooltail.broker.v1` for native observations and `spooltail.cancel.v1` when enabled. RabbitMQ with Redis must omit all `spooltail.*` flags. Portable clients need only the HTTP API. Broker protocols, acknowledgments, lease tokens and storage layout stay private to the adapter.

| Mode | SDK discovery and behavior |
| --- | --- |
| `standard` | Omit `interaction`, `conversation` and both corresponding flags. Submit once and read the outcome. No interaction intake. |
| `interactive` | Include the [interactions pair](#discover-and-submit) and at least one action. Omit the conversation pair. Reserve `message` and `restore` for conversational mode. |
| `conversational` | Include [both descriptor and flag pairs](#discover-an-opted-in-service). Match the profile's effects and output. A service may have no actions. Require the current revision on every command. |

### Validate forms and operations

Check that the interaction title and input schema equal the profile's values whenever both appear. Compare JSON values, ignoring object key order. Check unique action names, at most 64 actions and the existing built-in action shapes. Keep `cancel` on its own route. Perform these comparisons in application code alongside schema validation.

Use the closed scalar form subset for initial and action inputs. Require `type: object`, at most 64 named fields, no references, combinators or patterns, and `additionalProperties: false` or omission. Even on omission reject undeclared input fields. Use strings with optional length bounds, integers with optional inclusive bounds or booleans. Check that required names exist, bounds are ordered, enum values satisfy the field and any default validates. Defaults never supply missing required values. Reserve field names starting with `$`. Keep `parent_task_id`, `parent_service` and `parent_revision` out of the initial form and validate [child lineage](#discover-and-submit) separately inside the payload. The broader legacy interaction schema remains valid for services outside this extension.

Apply the same ID, idempotency, receipt, terminal and exclusive cursor rules on either backend. The Spooltail-specific record and lease examples below describe that adapter only. In the [Gateway API](gateway.openapi.yaml) qualify a new global ID as `{registration}~{local_id}`. Pass the **entire** ID unchanged for submission, reads, interactions, cancellation and usage on both aliases. The query on `POST /v1/tasks?service={registration}` selects the route. Preserve the meaning of the SDK's optional `service` field. Continue using the registered route for existing unqualified IDs.

## Submission and deduplication

`POST /tasks` takes one object with `task_id` and object `payload`. A new ID matches `[A-Za-z0-9][A-Za-z0-9._~-]{0,255}`. Existing read routes continue accepting legacy IDs. The request can include `created_at`, `service`, `task_type`, `correlation_id`, and `spec_version`. The version defaults to `"1.0"`. Omission and null are equivalent for `service`, `task_type`, and `correlation_id`. `created_at` and `spec_version` have no null form. The request uses only these fields.

The SDK binds the endpoint to a configured service and topic pair. It fills in an omitted service with the configured value. A supplied service must match that value. Gateway may mount the SDK paths under its existing service registration prefix. SDK-local paths in OpenAPI are relative to the registered service.

The SDK publishes a canonical work record with `event_id: "task"`. Explicit creation times are normalized to UTC. When the caller omits `created_at`, the first committed work record establishes it. For an equivalent retry the SDK reuses that record, including its timestamp. A retry that explicitly supplies a time must match the committed time after normalization. Submission equality compares normalized field values and the JSON payload, ignoring the order of object keys while preserving array order and JSON scalar types.

Spooltail deduplicates work by topic, task ID, and work event ID. With concurrent submissions, the first durable append determines the canonical record. If competing writes produce a broker conflict, the SDK checks the committed work record to distinguish a compatible retry from different input. For as long as that identity is retained, a compatible retry returns `202 {"task_id": "..."}` with no additional work record. Different input for the same retained ID returns `409` with a FastAPI `detail` string. A `202` confirms publication. Worker execution can occur later. Use a new ID for each independent task.

## Lifecycle, results, and execution identity

Work publication and status publication are distinct. `GET /status/{task_id}` returns `{task_id, event}` with the latest retained status, including any result. The route returns `404` before the first status or if none is retained. The outer `task_id` equals the event's `task_id`.

The SDK worker may report progress, such as `processing`, and settles its active work lease atomically with the terminal status in Spooltail. Producers use lower-case `completed`, `failed`, and, on cancellation-enabled services, `cancelled` for terminal outcomes. Other status values represent nonterminal progress. Each task has a single terminal outcome and no subsequent progress. A retried handler can report progress under a new attempt. Handlers with external side effects still need their own idempotency strategy.

`task_id` stays stable over all work deliveries. `correlation_id` joins related work across boundaries and an SDK worker may default it to the task ID. Each status record has a unique, stable `event_id` within its task's status journal. The SDK assigns an opaque `attempt_id` per claim and includes it on that claim's status events. Several events can share one attempt ID. Historical or externally produced status events may omit it.

When a trusted Cell invocation returns a Cell identifier, the SDK can add `meta.cell.cell_id` and, when supplied, `meta.cell.execution_id` to the corresponding attempt's status. The SDK passes the task and attempt IDs to the configured Cell invoker and checks the echoed IDs before attaching metadata. These fields link the SDK task timeline to Cell's audit evidence. Cell owns the execution and cleanup outcome, and the SDK owns translating it into task status. A missing Cell reference is valid, including when no sandbox was created.

## Discover Bridge support

[SDK 1.19.0 discovery](https://github.com/Relayna/relayna-sdk/blob/fe7d3b876ac7546eb392661de1efe6c91207b8c6/src/relayna/_service_routes.py)
uses the existing portable profile on both backends. **Neither Bridge
marker is required.** Keep the service usable when both are absent.
An individual validated `meta.bridge` update can still be displayed.
Never infer capabilities from task data, version strings or service names.

Producers that want to advertise support in advance may add **both**
`relayna.bridge.v1` to `feature_flags` and a top-level
`"bridge": {"version":"1.0","streaming":true}`. See `bridge_stream`
in [SDK OpenAPI](openapi.yaml). This optional collection 1.2.0 pairing
requires a valid [portable profile](#select-a-profile) with mode
`standard` or `interactive` and output `text`. Leave the closed
`service_profile` unchanged. Reject a partial, unsupported or inconsistent
advertisement. Ignore unrelated flags. Older clients can ignore the pair.

`streaming` indicates whether the service can produce [text deltas](#bridge-status).
False still permits other progress and failure codes. True promises neither
an update on every task nor a separate transport. Discover interactions,
cancellation and replay by their existing rules. Require explicit intent
for external effects and independent authorization on each route.
The advertisement provides no endpoints, credentials or access grants.

## Bridge status

Follow a [report and a shipment](../../docs/bridge.md) in the
[versioned examples](examples/bridge-1.2.0.json). Each branch of the
shipment example describes a separate run.

Collection 1.2.0 reserves the optional [`meta.bridge`](schemas/bridge.schema.json)
object for public updates from a portable text service. Clients can ignore it.
Use the same event envelope in latest status, history and replay. A service
can emit an ordinary status without Bridge metadata at any time.

| Status | Public fields and meaning |
| --- | --- |
| `running` | A single `phase` of `requesting`, `submitting`, `reconciling`, `polling` or `dispatching` describes work in progress. Phases may repeat. |
| `running` | `phase: "waiting"` with integer `progress` from 0 through 100 reports a percentage. Even 100 leaves the task open. Omit the update if unknown. |
| `running` | `phase: "streaming"` carries a positive integer `sequence` and nonempty string `delta`. Preserve whitespace. |
| `failed` | Only `code`, from the schema's fixed list. Never display an unrecognized value as upstream error text. |

Assemble deltas per registration and task, across attempts. Start at 1,
append each consecutive fragment once and ignore identical repeats.
For example, `"November"` followed by `" report"` gives `"November report"`.
On a missing or conflicting sequence, mark the preview incomplete and
recover from retained history. Never append across a hole. Only the Relayna
`event_id` advances the [replay cursor](#history-and-event-replay).
[Conversational partials](#reconstruct-output) replace the entire preview.
Keep the two representations separate. Discard provisional text on termination.
The authoritative answer is `completed.result.text`, even after a gap.

**Stop automatic resubmission on `outcome_unknown`.** The Relayna task
failed but the external operation may have succeeded. Reconcile with the
upstream through a trusted operator. Keep it blocked while uncertain.
Only after confirming non-execution may an operator authorize a fresh task
with a new ID and any required approval. No failure code grants retry
permission. Cancellation cannot reverse a write.

For an interactive effect, apply [InteractiveStatusEvent](#receipt-feedback-and-completion)
to **every** event, including dispatch, completion and denial. Send the
current revision with an approval. A receipt alone grants no approval.
A valid denial can have applied feedback and end in `approval_denied`.
[SDK 1.19.0](https://github.com/Relayna/relayna-sdk/blob/fe7d3b876ac7546eb392661de1efe6c91207b8c6/src/relayna/bridge/_effects.py)
omits `meta.interaction.revision` on post-approval dispatch and completion
and on post-denial failure. These events fail interactive validation on
both backends. Use a corrected producer for this flow.

Publish only reviewed public text and fixed codes. Keep raw upstream
requests, responses, error details, job handles, credentials, private
keys and checkpoint data out of all public fields, including messages,
results and discovery. Schema checks cannot establish that text is safe.

## Cancellation

`POST /tasks/{task_id}/cancel` takes no body. The SDK confirms a durable cancellation intent with `202 {"task_id":"..."}`. A retry uses the same intent identity and cannot enqueue additional cancellation work. An unknown task returns `404`. A terminal outcome already observed before acceptance returns `409`.

The worker checks the persistent intent before starting a handler and while it runs. If cancellation wins, the worker stops execution and settles its lease atomically with `cancelled`. A racing completion may win even after the caller receives `202`. Read latest status or replay to determine the outcome. External side effects already applied by a handler can persist after cancellation. Enable the route only with a broker that supports atomic `cancelled` completion. Older clients can keep using submission and reads without adopting cancellation.

## Interactive tasks

### Discover and submit

An enabled service returns both `relayna.interactions.v1` in `feature_flags` and a top-level `interaction` with `version: "1.0"` at `GET /relayna/capabilities`. Use the [capability schema](schemas/service-capability.schema.json) and the `translation` example in [SDK OpenAPI](openapi.yaml). If the flag or matching descriptor is absent, skip interactions. Ordinary tasks retain their existing payloads, progress names and replay rules.

Use the registration as the service ID. Titles and descriptions are display text. Gateway authenticates and checks the caller's grant for that registration on discovery, submission, reads, interactions and cancellation. A task handle, advertised action or parent reference grants no access.

Submit with the existing `POST /tasks`. Validate `payload` against `interaction.input_schema` and custom action `input` against the named entry in `interaction.actions`. Each input schema must be a valid, self-contained Draft 2020-12 JSON Schema with root `type: object`. Resolve any fragment references within that input schema alone. Reject unresolved or external references without fetching them. Form renderers can use `title`, `enum`, `default` and `required` with string, boolean and integer fields. A default is a hint. Validate the submitted values even when a client rendered the form.

Create a child by submitting a **new task ID**. Optional `parent_task_id`, `parent_service` and `parent_revision` belong inside `payload` and may also appear in the child's `meta.interaction`. Validate these fields with `InteractiveTaskSubmission` for opted-in tasks. Each child has its own revisions, receipts, questions, cancellation and replay cursor. An action on the child cannot decide a question on its parent.

### Send an interaction

Use `POST /tasks/{task_id}/interactions` on the SDK. Through Gateway use `POST /services/{service}/tasks/{task_id}/interactions` or `POST /v1/tasks/{service}~{id}/interactions`. Both address the same registered task. Preserve the entire task ID, including any embedded `~`.

```json
{
  "interaction_id": "answer-2",
  "action": "answer",
  "question_id": "q1",
  "expected_revision": 0,
  "input": {"answer": "Financial institution"}
}
```

Use the [new task ID syntax](#submission-and-deduplication) for interaction and question IDs. Each request requires a stable `interaction_id`, a lowercase snake_case `action` and an object `input`. Optional `expected_revision` is a nonnegative integer precondition. Use the current task's `allowed_actions` when supplied. Availability can change before the worker handles a request.

| Action | Input | Decision |
| --- | --- | --- |
| `answer` | `{"answer":"Financial institution"}` | Requires the current input question's `question_id`. Respect its choices when given. |
| `approve` | `{"approved":false}` | Requires the current approval question's `question_id`. A negative decision can be applied successfully. |
| `pause`, `resume` | `{}` | Pause work or continue a paused task. |
| Advertised custom action | For example, `change_language` takes `{"language":"Spanish"}` | Validate against that action's input schema. |
| `cancel` | No body | Use the existing [cancellation route](#cancellation) even when `cancel` appears in `allowed_actions`. |

### Receipt, feedback and completion

1. Validate the request. Invalid shapes, including a missing required `question_id`, return `422`. An unknown task returns `404`. On durable receipt return `202 {"task_id":"translate-1","interaction_id":"answer-2","status":"received","offset":8}`. The receipt's `offset` is a nonnegative integer. Only the worker decides whether the action takes effect.
2. Scope deduplication to the registered task and interaction ID. An identical retry returns the original receipt and offset without reapplying the action, including after sealing while the receipt is retained. Compare the entire request using submission JSON equality. Reusing the ID with changed input, action, question or revision returns `409`. Use a fresh ID for a new decision.
3. At application time check the task's current state, allowed action and any expected revision. For answers and approvals require a live, matching question on that task of the right kind. Reject missing, already resolved, expired or mismatched questions, invalid choices and stale revisions. A well-formed request can reach the worker after its question expires.
4. Emit a `feedback` status with `meta.interaction` containing `interaction_id`, `action`, `disposition` (`applied` or `rejected`) and the resulting `revision`. Advance the revision for an applied change. Rejection leaves it unchanged. An optional `reason` should explain the decision safely. Keep private inputs, answers and credentials out of metadata, including prompts and reasons.
5. Seal intake before completing. Account for interactions accepted before the seal so a racing request cannot silently disappear. Reject new IDs after the seal with `409`. Read the single terminal status for the outcome.

Interactive producers use `InteractiveStatusEvent`, an extension of the existing status envelope. Only `revision` is required in `meta.interaction` outside feedback. A `question` has `id`, `prompt`, optional string `choices` and optional RFC 3339 `expires_at` with a time zone. Omitted `allowed_actions` supplies no action list. An empty list offers no actions.

`running`, `waiting_for_input`, `waiting_for_approval`, `paused`, `revising`, `feedback` and `finalizing` are nonterminal. Only `completed`, `failed` and `cancelled` end replay. Read the same envelopes through latest status, history and SSE `status` frames. A later event can replace feedback in latest status, so follow [history and replay](#history-and-event-replay) by `event_id` to correlate a receipt. The [translation trace](../../docs/trace.md#follow-an-interactive-task) shows a rejected and an applied answer.

## Conversational services

### Discover an opted-in service

Use the [conversation schemas](schemas/conversation.schema.json) and the `translate` example in [SDK OpenAPI](openapi.yaml). Look for **both** `relayna.interactions.v1` and `relayna.conversation.v1` in `feature_flags` with corresponding top-level `interaction` and `conversation` objects at version `"1.0"`. All seven conversation fields are required on opt-in. A service can participate with an empty `interaction.actions` list.

| Field | How to use it |
| --- | --- |
| `version` | Select this profile only for `"1.0"`. |
| `natural_language` | A boolean matching the presence of the `message` action. A separate planner can still select a structured service when false. |
| `strategy` | `live` edits an active task, `incremental` revises affected portions, `reexecute` starts new work, `postprocess` transforms earlier output, `clarify` asks for input and `read_only` answers without editing. |
| `streaming` | A boolean indicating support for cumulative partial text. Ordinary status replay works independently. |
| `revisions` | A boolean indicating support for published content snapshots. Check for the advertised `restore` action separately. |
| `side_effects` | `read_only` or `external`. Never automatically start an external-effect service. |
| `output` | `text` or `sources`, both carried in `result.text`. |

Gateway forwards this document under the same registration grant. If the conversation pair is missing, inconsistent or unsupported, use only independently discovered features. Existing clients can ignore the flag, descriptor, `meta.conversation` and `meta.revision_usage`. Plain interaction services retain their own custom action schemas and optional `expected_revision`. Task commands, status names, terminal markers and cursor formats are unchanged. Gateway can also expose a [read-only usage view](#account-for-published-revisions). The [coordinator preview](../preview/README.md) is a separate Deploy API.

### Act on the current task

Use the [interaction routes and receipt rules](#send-an-interaction). On an opted-in service validate `ConversationInteraction` and the advertised action input. Send the **current** `meta.interaction.revision` as `expected_revision` with each command, including a message that could be interpreted as an edit. Check it again at application time. Reject stale commands. A retry preserves the entire original body.

- Send `action: "message"` with `input: {"text":"What language is this?"}` when natural language is enabled and the action is available. Return the reply in the ordinary status `message` and put the interaction ID in `meta.conversation.reply_to`. A read-only answer can have applied feedback while leaving both revisions unchanged. An applied edit advances the interaction revision.
- Send `action: "restore"` with `input: {"content_revision":1}` to select a complete, published snapshot on this task. Reject unknown, private or incomplete selections. Copy the selected text into a **new** snapshot with the next number and point `parent_content_revision` at the selection. Earlier snapshots remain immutable.
- Keep question IDs, expiry, action availability, pause, resume, cancellation and intake sealing as defined for interactive tasks. Text cannot authorize approval or finish. Never expose unapproved draft text through replies, metadata, partials, snapshots or child inputs. Withhold restore and finish while gated. When offered, `finish` takes `{}` and requires an explicit decision on complete content. Wait for terminal status.

Contextual requests such as “keep technical terms in English”, “apply that to the next paragraph” or “restore paragraph 2 from version 1” use the same guarded `message` action. Resolve references against the current task's published history. A paragraph edit makes a new version, while `restore` selects a whole snapshot. Ask a clarification question if the target is ambiguous. A request for an explanation or preview grants no permission to change the draft. Keep private reasoning out of responses.

### Reconstruct output

The worker owns the durable state. Clients reconstruct a view from retained events in append order. `meta.conversation` is optional and contains at least one defined field when present. Keep raw input, drafts and secrets out of metadata. An optional `description` is a public label of at most 256 characters.

| Identity | Scope and rule |
| --- | --- |
| `meta.interaction.revision` | Nonnegative command precondition for one task. Pause or finish can advance it without changing text. |
| `partial: true` and `sequence` | Within one interaction revision, increase the nonnegative sequence on each partial. Replace the display with the cumulative `result.text`. Clear it on supersession, complete publication or termination. A partial has no snapshot number and cannot be finished, restored or reused. |
| `content_revision` | Start at 1 per task. Allocate the next number only for a newly published complete snapshot with `result.text`. Publishing the same snapshot again retains its number and text. A complete draft can precede terminal completion. |
| `parent_content_revision` | Optional earlier published snapshot on the same task. Validate existence and ordering against durable state. A branch can skip intervening revisions. |
| `event_id` | Exclusive cursor for this service and task, including partials and repeated snapshots. Use [history and replay](#history-and-event-replay) to resume. |

For `output: "sources"`, encode an array of objects with string `title`, `url` and `snippet` in `result.text`. An optional `result.sources` carries the same array. Apply `SourceResult`, parse the string, validate it against `$defs/sources` and compare both representations when present. JSON Schema's `contentSchema` is an annotation. Treat all retrieved content as untrusted data.

A follow-up after termination starts a new task. Use [child lineage](#discover-and-submit) in its payload. `parent_revision` identifies the parent's interaction revision. The preview coordinator uses zero for a completed portable standard parent with no interaction revision. Snapshot selection happens before SDK submission. Never substitute a content number, receipt offset or cursor for that revision.

### Interrupt a render

Workers can combine provider chunks into short updates within a single paragraph. Publish cumulative public text, including any unchanged prefix, in ordinary SSE status events. Consumers replace the displayed partial on each update. They must never concatenate these events. A reconnect uses the last processed event ID even when the next partial's sequence restarts at zero.

Process controls while the provider is still streaming. When an applied edit supersedes the render, stop its provider stream and registered downstream work promptly. Discard buffered or late chunks and recheck the active revision before publishing a partial or committing a snapshot. The replacement continues on the same task with a new interaction revision. It can reuse unchanged segments. Superseding a render leaves the task open.

If [task cancellation](#cancellation) wins, propagate it downstream, close the provider stream, discard unpublished work and settle once as `cancelled`. Preserve previously published snapshots. Neither a disconnected observer nor a cancelled render by itself ends a task. See the `superseded` stream in [SDK OpenAPI](openapi.yaml).

### Account for published revisions

On a complete public snapshot, a service can add [RevisionUsage](schemas/conversation.schema.json) at `meta.revision_usage`, alongside `meta.conversation`. Require `running`, `revising` or `completed`, a positive `content_revision` and string `result.text`. Omit usage for partials, questions, feedback, private work and unsuccessful outcomes. The existing conversation descriptor and metadata shape stay unchanged.

| Measurement | Meaning |
| --- | --- |
| `latency_ms` | Required nonnegative integer. Elapsed worker rendering time for this version in milliseconds. |
| `input_tokens`, `output_tokens` | Optional nonnegative integer counts reported by the provider. Include model operations for this edit when known. |
| `estimated_cost_usd` | Optional finite nonnegative number. Apply configured input and output rates per million tokens to the corresponding counts. |
| `model`, `reused_segments` | Optional public model name and nonnegative integer count of reused segments. |

Omit unknown values. Report zero only when measured. Never include prompts, raw provider responses or credentials. Repeating a snapshot, including on Finish, preserves its usage exactly. Count it once per registration, task and content revision, regardless of event ID or interaction revision. A restored version has its own rendering measurements. See the [translation trace](../../docs/trace.md#restore-a-published-translation).

When task and conversation support are both enabled, [Gateway](gateway.openapi.yaml) can serve `GET /services/{service}/tasks/{task_id}/revisions/usage` and `GET /v1/tasks/{service}~{id}/revisions/usage` under the same registration grant. Supply no body or pagination. The response echoes the path ID and lists measured versions in ascending order. Gateway reads retained SDK history, keeps one valid report per content revision and omits unsafe model identifiers. Empty history yields `revisions: []` and `history_truncated: false`. A snapshot with no measurements contributes no row.

Treat `history_truncated: true` as incomplete evidence. A missing snapshot number, cursor gap, stalled cursor or scan limit can cause it. Gateway reads at most 16 pages of up to 1 MiB each and tracks at most 1024 distinct snapshots. A page over the size limit fails the request. This service estimate is separate from Gateway's HTTP request ledger. Reading it adds no charges and clients must never add the two reports together.

## Discovery and observations

Read `GET /relayna/capabilities` to discover a service's SDK version, topology, route IDs, and feature flags. Gateway forwards discovery under the same authorized service registration prefix. `spooltail.task_history.v1` selects task-scoped broker replay. `spooltail.cancel.v1` advertises the cancellation route. `spooltail.broker.v1` advertises `GET /relayna/broker`, which returns nonnegative broker-wide counters and may include the configured broker version. Treat earlier profiles without these optional flags according to the capabilities they advertise.

Gateway owns `GET /services/{registration}/tasks/{task_id}/usage` and checks the caller's registration grant. The response gives the scoped usage totals and up to 100 latest observations. An empty ledger returns zero totals, an empty observations array, and null cost. An observation can carry the SDK attempt as `run_id` when the trusted execution path established that correlation. The request ID and the optional trace ID identify the observed HTTP request. Worker attribution comes from the trusted invocation path. Studio can separately read Gateway's operator usage API with a scoped `usage:read` credential. Gateway accounting and Cell evidence remain separate from broker task status.

When scoped inference is enabled in standalone Cell, SDK status may include `meta.cell.inference` with the first 64 task inference events in journal order and a `truncated` flag if further matching events exist. Each event carries its ID, timestamp, a decision (`allow`, `deny`, `result`, or `error`), and optionally an HTTP status or a fixed, payload-safe reason code. The summary comes from trusted Cell audit records correlated by Cell ID. Inference request bodies, responses, and credentials are outside this summary.

## History and event replay

`GET /history/{task_id}?after=<event_id>` returns `{task_id, count, events}` in broker append order, even if wall clocks disagree. Every event belongs to the named task. The page holds up to 64 events and `count` is the number returned. Omit `after` to start at the first retained event. Continue from the last returned `event_id` until the page is empty. An empty history is a successful response, including before the first status event.

`GET /events/{task_id}` uses UTF-8 server-sent events. Without `Last-Event-ID`, the stream starts from the earliest retained event. With it, the stream begins strictly after that event, replays retained records in broker order, and continues with live updates. Each `status` frame carries an envelope and an SSE `id` equal to its `event_id`. Control frames `ready`, `gap`, and `error` carry JSON and have no SSE `id`. Clients keep their cursor from the last processed status. Close the stream after a terminal status. Resuming from a retained terminal event returns no further status. Clients that already have a terminal status should skip reconnecting, and can use latest status to recover when an older broker leaves that stream open.

Cursors are opaque and scoped to the service and task's status journal. Compare them for identity, pass them back unchanged, and use broker order instead of trying to sort them. A cursor that cannot be resolved yields an SSE `gap` and closes the stream. History reports the same condition as `410 Gone` with `{"detail":{"earliest_event_id":"..."}}`. In both cases `earliest_event_id` can be null when no status remains. On a gap, discard the stale cursor, consult latest status if needed, and restart without a cursor to include the earliest retained event. Passing the earliest ID as `after` would skip that event. Retention limits historical replay and deduplication. Studio should report an incomplete timeline when retained evidence has a gap.

## MCP Tasks for agents

Use the [MCP specification](https://modelcontextprotocol.io/specification/2026-07-28)
and [Tasks extension](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks)
for wire formats and negotiation. The following binding describes the
[SDK 1.19.0 server](https://github.com/Relayna/relayna-sdk/blob/fe7d3b876ac7546eb392661de1efe6c91207b8c6/src/relayna/bridge/tasks.py).
Its optional Streamable HTTP application exposes `POST /mcp` for **one**
standard, read-only, cancellable text service. See the eligibility schema in
`x-relayna-mcp-tasks` in [SDK OpenAPI](openapi.yaml). A matching profile
alone says nothing about whether this application is mounted.

The outbound [MCPBridge client](https://github.com/Relayna/relayna-sdk/blob/fe7d3b876ac7546eb392661de1efe6c91207b8c6/src/relayna/bridge/_mcp.py)
lets a worker call one configured upstream tool. An agent-facing server
can wrap a compatible service even when the worker uses HTTP. Neither
direction enables the other. Gateway 1.11.1's [registered task routes](https://github.com/Relayna/relayna-gateway/blob/ce47a85aed312a7416fb0678520d36639041b9a9/crates/gateway-proxy/src/pingora_plane.rs#L4736)
and [global task aliases](https://github.com/Relayna/relayna-gateway/blob/ce47a85aed312a7416fb0678520d36639041b9a9/crates/gateway-proxy/src/task_api.rs#L20)
provide no MCP Tasks mount or ownership check.

### Admit an agent request

Protect the entire mount, including discovery. Authorize each request
using a stable tenant-scoped principal from trusted authentication.
Bind ownership before submitting work. Recheck owner, access and lifetime
on every lookup and cancellation. Keep ownership private and retained with
the task for at least its advertised lifetime. For well-formed IDs, return
the same `-32602` unknown-task error for foreign, missing and expired tasks.
Expiry limits MCP access and does not cancel work. Protect any parallel
portable routes independently. A task ID alone grants no access.

Follow the [agent example](https://github.com/Relayna/relayna-sdk/blob/fe7d3b876ac7546eb392661de1efe6c91207b8c6/examples/bridge_tasks.py)
using protocol `2026-07-28`. Declare `io.modelcontextprotocol/tasks` in
client capabilities on each request. SDK 1.19.0 rejects a tool call
missing this capability before admission with `-32021`.

| Operation | SDK binding |
| --- | --- |
| `server/discover` | Check for the Tasks extension in the server's capabilities. Portable feature flags cannot negotiate MCP. |
| `tools/list` | Read the authorized tool name and input schema. |
| `tools/call` | Submit validated arguments to that tool. The server verifies lookup before returning `resultType: "task"`. Save the opaque `taskId`. Each new call can create new work. |
| `tasks/get` | Poll with the same `taskId` at the suggested interval. Inspect both task status and nested tool result. |
| `tasks/cancel` | Request cooperative cancellation. The `resultType: "complete"` reply acknowledges this request. Poll again because completion can win. |

### Interpret the result

For example, a report waiting for its worker appears as `working`. On
Relayna completion, the MCP task is `completed` and its tool result
contains the public report text with `isError: false`. On Relayna failure,
the task is also `completed`, with `isError: true` and generic text
`Operation failed`. Keep private failure details out of agent responses.
Cancellation that wins appears as `cancelled`. Use `tasks/get` to retrieve
the outcome. This SDK binding supports polling only. It has no
`tasks/update`, task listing, separate result method or push notifications.
Use the [portable interaction routes](#send-an-interaction) for approvals.

## Status over WebSocket

The optional [SDK 1.19.0 router](https://github.com/Relayna/relayna-sdk/blob/fe7d3b876ac7546eb392661de1efe6c91207b8c6/src/relayna/bridge/_websocket.py)
mounts separately at `/ws/{task_id}`. It works with portable services
independently of Bridge discovery. See the `x-relayna-status-websocket`
extension in [SDK OpenAPI](openapi.yaml) and the [subscription and frame
schemas](schemas/status-websocket.schema.json). This is a WebSocket upgrade.
[Gateway 1.11.1 task routes](https://github.com/Relayna/relayna-gateway/blob/ce47a85aed312a7416fb0678520d36639041b9a9/crates/gateway-proxy/src/pingora_plane.rs#L4736)
and [global aliases](https://github.com/Relayna/relayna-gateway/blob/ce47a85aed312a7416fb0678520d36639041b9a9/crates/gateway-proxy/src/task_api.rs#L20)
do not provide this binding. Use a trusted, explicitly configured mount.

Use WSS in production. Authenticate before upgrade, validate browser Origin
against trusted origins and check the principal's tenant, service and full
task ID on **every** connection. Only an explicit allow decision permits
a subscription. Deny before reading the journal or exposing task existence.
Keep credentials out of URLs. The path uses [new task ID syntax](#submission-and-deduplication).
Supply only optional `after`, a URL-encoded Relayna event ID (1–512 characters
decoded in this SDK). If it cannot be represented, use history instead.
The client sends no application messages.

Each server text message contains one JSON object. In normal operation
expect `ready` followed by zero or more `status` messages in append order,
first retained and then live. A gap or error can occur before readiness.
There is no outer frame ID.

| `event` | `data` and client behavior |
| --- | --- |
| `ready` | Empty object. The subscription is open. |
| `status` | Original [status](schemas/status-event.schema.json) for the requested task. Reject a task mismatch. Advance the cursor to `data.event_id` only after processing. |
| `gap` | `earliest_event_id` or null inside the object. Mark history incomplete, discard the stale cursor and rebuild from authorized history **without** `after`. |
| `error` | `{"error":"Subscription unavailable"}`. Keep the last processed cursor. Reauthorize and retry with backoff. |

For example, after processing `update-z` for `reports~nov`, reconnect to
`/ws/reports~nov?after=update-z`. This excludes exactly the same prefix as
`GET /history/reports~nov?after=update-z` or SSE with `Last-Event-ID: update-z`.
Omit the cursor to include the earliest retained event. Never use an
upstream ID, delta sequence, receipt offset or revision. Control messages
have no cursor. After a gap, reconnect from the last event actually
processed during recovery, or without a cursor if none remains.

A terminal status, gap or error ends the subscription. Resuming after a
retained terminal yields no more statuses. Skip reconnecting once terminal.
A close alone never establishes completion or cancels work. On unexpected
disconnect check latest status or resume exclusively. SDK 1.19.0 closes
on client input (1008) or slow sends (1013). Back off before retrying a
slow subscription and correct policy violations before reconnecting.

## Spooltail interoperability

Spooltail owns its native [`spooltail.v1` Protobuf service](https://github.com/Relayna/relayna-spooltail/blob/272f9c694b3513df1e1a028066af2ad650b87a35/proto/spooltail/v1/spooltail.proto). Integrations use that service by reference and use the native SDK for journal reads, claims, settlement, and subscriptions. The native transport stores JSON objects in its event bytes and uses task and event IDs for addressing. Its completion and subscription operations recognize terminal status markers. Relayna payloads, results, attempt IDs, and Cell metadata are SDK-level content. Work and status offsets and lease generations stay internal to the native adapter. The interaction receipt's `offset` identifies the durable append and has no role in status replay. A change to the native Protobuf contract is governed by Spooltail.
