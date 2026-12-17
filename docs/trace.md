# Trace one task across the contracts

Follow `task-42` from an HTTP request through a disconnected event stream to its result. These are synthetic examples from the two OpenAPI documents and the work schema. The [local stack](quickstart.md) uses a different handler and generates fresh IDs.

## Read the fixtures together

From the repository root, activate the [validation environment](validation.md#run-the-contract-suite) with Python 3.12 and PyYAML. This reads local files only and uses the smoke script’s parser for the example server-sent events (SSE).

```sh
python - <<'PY'
import json
from pathlib import Path
import yaml
from deploy.smoke import parse_sse

root = Path("contracts/v1.0")
sdk = yaml.safe_load((root / "openapi.yaml").read_text())["paths"]
gateway = yaml.safe_load((root / "gateway.openapi.yaml").read_text())["paths"]
submit = sdk["/tasks"]["post"]["requestBody"]["content"]["application/json"]["example"]
work = json.loads((root / "schemas/task-envelope.schema.json").read_text())["examples"][0]

def response(paths, route, media="application/json"):
    return paths[route]["get"]["responses"]["200"]["content"][media]

stream = response(sdk, "/events/{task_id}", "text/event-stream")["examples"]["status"]["value"]
events = [data for kind, _, data in parse_sse(stream) if kind == "status"]
latest = response(sdk, "/status/{task_id}")["example"]["event"]
usage = response(gateway, "/services/{registration}/tasks/{task_id}/usage")["example"]
assert all(item["task_id"] == submit["task_id"] for item in [work, *events, latest, usage])
assert work["payload"] == submit["payload"] and events[-1] == latest
assert usage["observations"][0]["run_id"] == latest["attempt_id"]
print(work["task_id"], work["service"], work["event_id"], work["payload"])
for event in events:
    print(event["event_id"], event["attempt_id"], event["status"])
print(latest["result"], latest["meta"]["cell"]["cell_id"])
print(usage["service"], usage["total_tokens"], "tokens")
PY
```

Expect these values at [73272a77fa9b](https://github.com/Relayna/relayna-protocol/tree/73272a77fa9bd8e6130ec3c95fed62da2dc287f8/contracts/v1.0).

```text
task-42 calculations task {'number': 21}
status-r9 attempt-x8 processing
status-h3 attempt-x8 completed
{'doubled': 42} cell-y4
reference 14 tokens
```

## Submit and confirm publication

The [SDK service](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/openapi.yaml) accepts this example at `POST /tasks`. Through Gateway, prefix SDK paths with `/services/{registration}`. The Gateway registration `reference` and configured SDK service `calculations` can differ.

```json
{
  "task_id": "task-42",
  "payload": {"number": 21},
  "task_type": "double",
  "correlation_id": "request-19"
}
```

The SDK supplies the service, a creation time and `spec_version: "1.0"`. The [Spooltail work record](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/schemas/task-envelope.schema.json) also has `event_id: "task"`. Keep that field out of the HTTP request. Spooltail deduplicates by topic, task ID and work event ID while that identity is retained.

A `202` with `{"task_id":"task-42"}` confirms durable publication. If the response is lost, retry the same ID and input. Keep an omitted timestamp omitted. An explicit timestamp must equal the committed time after UTC normalization. Object key order can change. Array order and JSON scalar types must match. For a new task choose a fresh ID.

## Recover after a disconnect

The worker claims the task as `attempt-x8` and publishes `processing` with status event ID `status-r9`. A new claim can have a different attempt ID. The task ID remains stable. Suppose the client processes that event, saves its ID and disconnects.

| Read | How to resume | What to expect |
| --- | --- | --- |
| History | `GET /history/task-42?after=status-r9` | Events **after** that cursor in broker order. Continue from each page's last ID until the page is empty. Each page holds up to 64 events. |
| Server-sent events (SSE) | `GET /events/task-42` with `Last-Event-ID: status-r9` | Replay after the saved ID and follow live updates. Save the SSE `id` only after handling its `status` data. Control frames `ready`, `gap` and `error` have no ID. |
| Latest status | `GET /status/task-42` | In this example the nested `event` equals the last SSE status, `status-h3`, with `result.doubled` equal to 42. |

Treat IDs as opaque. Scope a cursor to the service and task, URL-encode it in a query, and never sort by ID or timestamp. Close the stream on `completed`, `failed` or `cancelled`. A client that already has the terminal event can stop reconnecting.

## Follow an interactive task

The `translation` examples in [SDK OpenAPI](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/openapi.yaml) follow a second task. Its registration is `translation`. Check `GET /services/translation/relayna/capabilities` for `relayna.interactions.v1` and the matching `interaction` descriptor. Submit `{"task_id":"translate-1","payload":{"text":"The bank is close.","language":"French"}}` under that registration.

| Status event ID | Status | Revision | What happened |
| --- | --- | --- | --- |
| `status-w` | `waiting_for_input` | 0 | The worker asks “Which bank?” with question ID `q1`. |
| `status-x` | `feedback` | 0 | `answer-1` named a stale question, `q0`. The worker rejected it despite the durable receipt at offset 7. |
| `status-a` | `feedback` | 1 | `answer-2` named `q1`. The worker applied the answer received at offset 8. |
| `status-f` | `finalizing` | 1 | The action list is empty. Keep reading. |
| `status-c` | `completed` | 1 | The result is available in `result.translation`. |

After `status-x`, send the corrected answer to `POST /services/translation/tasks/translate-1/interactions` or its Gateway alias `POST /v1/tasks/translation~translate-1/interactions`.

```json
{"interaction_id":"answer-2","action":"answer","question_id":"q1","expected_revision":0,"input":{"answer":"Financial institution"}}
```

If the response is lost, retry that identical request. Changing `answer-1` in place would conflict. If the stream disconnects after `status-x`, resume with `Last-Event-ID: status-x`. The SSE example replays the last three rows in order. The stream uses `event: status` even for feedback. Match `meta.interaction.interaction_id` to the receipt, and keep the event ID as the cursor.

See the [interactive task contract](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/README.md#interactive-tasks) for approvals, pause, resume, cancellation, child tasks and sealing. Run the [fixture checks](validation.md#isolate-a-failure) with `-k InteractionTests` to check the wire examples offline.

## Restore a published translation

Use the `translate` capability and `conversation` history examples in SDK OpenAPI. Submit `{"task_id":"translate-3","payload":{"text":"Hello everyone.","language":"French"}}` to the opted-in service. The following numbers belong to this task only.

| Event ID | Interaction revision | Content revision | What to display |
| --- | --- | --- | --- |
| `draft-a` | 0 | 1 | Complete French draft. |
| `reply-b` | 0 | — | Reply to `ask-1` in `message`. Keep the French draft. |
| `edit-c` | 1 | — | The worker applied the request for Spanish. |
| `part-d`, `part-e` | 1 | — | Replace “Hola” with “Hola a todos” as the sequence advances from 0 to 1. |
| `draft-f` | 1 | 2 | Complete Spanish draft. |
| `restore-g`, `draft-h` | 2 | 3 | The restore applied. Snapshot 3 copies snapshot 1 and points back to it. Snapshot 2 remains available. |
| `finish-i`, `done-j` | 3 | 3 | Finish applied, followed by terminal completion with the same French snapshot. |

At `draft-f`, send this request to `POST /services/translate/tasks/translate-3/interactions`.

```json
{"interaction_id":"restore-1","action":"restore","expected_revision":1,"input":{"content_revision":1}}
```

Here the two numbers happen to coincide. At `draft-h`, finishing requires `expected_revision: 2` even though the displayed content is revision 3. Resume with `Last-Event-ID: draft-h` to get the last two status frames in the SSE example. Run the [offline checks](validation.md#isolate-a-failure) with `-k ConversationTests`.

Compare `meta.revision_usage` in history with `GET /v1/tasks/translate~translate-3/revisions/usage` on an enabled Gateway. Draft 1 has no measurements. Draft 2 took 812 ms with 30 input and 5 output tokens. Restoring draft 1 took 2 ms and reused one segment. Both `draft-h` and `done-j` report that same measurement for version 3. Expect **two** rows, numbered 2 and 3. Leave the restore's unknown cost blank. Keep this estimate separate from the request ledger below.

## Correlate execution and usage

- **Studio** reads the SDK timeline. Compare the task and event IDs before comparing results. A missing attempt ID is valid on some historical events.
- **Cell** owns sandbox evidence. Here `meta.cell.cell_id` is `cell-y4` and the optional execution ID is `exec-p2`. Cell metadata requires an attempt ID. A scoped inference summary holds up to the first 64 matching audit events. Check `truncated` before treating it as complete.
- **Gateway** serves `GET /services/reference/tasks/task-42/usage` with a registration grant. The [usage example](https://github.com/Relayna/relayna-protocol/blob/main/contracts/v1.0/gateway.openapi.yaml) has 10 input and 4 output tokens. A trusted path recorded `run_id: "attempt-x8"`. This field can be null. The HTTP request ID happens to match the task's correlation label here. Use the recorded attempt link for attribution.

## Diagnose a surprising response

| Signal | Safe next step |
| --- | --- |
| Submission `422` | Check the [request schema](validation.md#check-a-candidate-submission), configured SDK service and timestamp. Correct the input before retrying. |
| Submission `409` | The retained ID already identifies different input. Stop retrying and reconcile the original work before creating another task. |
| Status `404` or empty history after `202` | There may be no retained status yet. Check the service, worker and retention window. Bound polling and investigate before repeating any side effects. |
| History `410` or SSE `gap` | Mark the timeline incomplete. Discard the stale cursor and restart without one. Passing `earliest_event_id` as the cursor would skip that event. It may be null. |
| Cancellation `202`, `404` or `409` | On an [enabled service](components.md#discover-the-service), `POST /tasks/{task_id}/cancel` has no body. A `202` confirms intent and completion may still win. A `404` means unknown task and a `409` means already terminal. Check status before acting again. |
| Usage `401`, `403` or empty observations | Verify authentication and the explicit registration grant. Stop on denial. A successful empty ledger has zero totals and null cost. Check SDK status for the outcome. |
