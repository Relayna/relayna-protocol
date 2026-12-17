# Validate the fixtures

Run the checks against a local checkout before connecting a client to a service. The examples live inside the schemas and OpenAPI documents. The [test harness](https://github.com/Relayna/relayna-protocol/blob/main/tests/test_contracts.py) resolves references locally and checks both accepted and rejected cases.

## Run the contract suite

Use Git, a POSIX shell and Python 3.12 with `venv` and pip. Install packages once with access to your package index. The contract tests need no network services. Run all blocks from the repository root in the same shell.

```sh
work=$(mktemp -d)
python3.12 -m venv "$work/venv"
. "$work/venv/bin/activate"
python -m pip install -r tests/requirements.txt
```

Record the checkout alongside the result.

```sh
git rev-parse --short=12 HEAD
python --version
python -m unittest discover -s tests -p 'test_contracts.py'
```

[![A terminal shows Git revision 73272a77fa9b, Python 3.12.16, six dots and OK from unittest.](assets/contract-validation.png)](assets/contract-validation.png)

*Local run on [untagged main at 73272a77fa9b](https://github.com/Relayna/relayna-protocol/commit/73272a77fa9bd8e6130ec3c95fed62da2dc287f8). The terminal shows all six contract tests passing. Your revision and elapsed time may differ.*

Expect exit code zero, `Ran 6 tests` and `OK` at that revision. Zero discovered tests gives no evidence of compatibility. A passing run covers the examples and validation rules. Use the [integration smoke test](quickstart.md) to check running components.

## Check a candidate submission

Use the same validator and format checker as the suite. The following probe validates an in-memory request, then deliberately passes a list where the SDK expects an object. No files or services are changed.

```sh
PYTHONPATH=tests python - <<'PY'
from jsonschema import ValidationError
from test_contracts import check

ref = "#/components/schemas/TaskSubmission"
request = {"task_id": "task-42", "payload": {"number": 21}}
check(request, ref)
print("Accepted shape:", request["task_id"])
try:
    check({**request, "payload": []}, ref)
except ValidationError as error:
    print(error.json_path, error.message)
else:
    raise SystemExit("Unexpectedly accepted an array payload")
PY
```

Expect `Accepted shape: task-42` followed by `$.payload [] is not of type 'object'`. This checks shape only. A running SDK also checks the configured service and existing task identity.

For a new submission use 1–256 ASCII characters matching `[A-Za-z0-9][A-Za-z0-9._~-]{0,255}`. Send a JSON object as `payload`. Optional `service`, `task_type` and `correlation_id` accept null. Omit `created_at` and `spec_version` to use defaults, or supply a time with a zone and the string `"1.0"`. Extra submission fields such as `attempt_id` fail validation.

## Isolate a failure

Run with verbose output. To focus on one test, use a substring of the failing method name.

```sh
python -m unittest discover -s tests -p 'test_contracts.py' -v
python -m unittest discover -s tests -p 'test_contracts.py' -k sse -v
python -m unittest discover -s tests -p 'test_contracts.py' -k InteractionTests -v
```

The second command checks SSE frames against the status schemas and the resumed translation stream against history. The third checks the [interactive task fixtures](trace.md#follow-an-interactive-task). Read the first failing subtest's schema, path or stream and the instance path in the exception.

| Symptom | Where to look |
| --- | --- |
| Zero tests, import error or unresolved reference | Check the working directory, activated interpreter, installed requirements and complete `contracts/v1.0/schemas/` tree. Keep the SDK, Gateway and preview OpenAPI files in their original directories. |
| Document or HTTP example failure | Check the referenced schema, response code, outer and nested task IDs, and that history `count` equals the page length. |
| SSE failure | Check the final blank line, control frames without IDs, status IDs matching `data.event_id` and the [terminal event comparison](trace.md#recover-after-a-disconnect). |
| Rejected work or status record | Compare the submission and work definitions. Check the reserved work ID, object result, and required cell and attempt IDs when Cell metadata is present. |
| Portable discovery or routing failure | Run with `-k PortableServiceTests`. Compare [both backends and all three modes](portable-services.md#choose-a-mode), profile and flag pairs, form equality and the full qualified ID on both Gateway paths. |
| Interaction failure | Check the flag and descriptor together, validate the named action's input schema and compare the task, question and interaction IDs. Check the revision before and after rejected feedback. |
| Conversation failure | Check both capability pairs. [Follow the restore](trace.md#restore-a-published-translation) and compare the command precondition, content number and replay cursor separately. Use `-k ConversationTests` for these fixtures. |
| Coordinator preview failure | Use `-k CoordinatorPreviewTests`. Check the session header, UUIDs, mutually exclusive turn types, dependencies and node generations. |
| Usage or observation failure | Resolve usage from the Gateway document. Check the 100-observation limit, Cell's 64-event bound and the allowed inference decisions and reason codes. |

If a clean checkout fails, stop before deploying or changing the schema to accept the sample. Report the commit, test name, schema path and a minimal synthetic input to the [owning component](index.md#choose-a-deployment-profile). Keep real payloads and credentials out of reports.

## Check portable discovery

Run `python -m unittest discover -s tests -p 'test_contracts.py' -k PortableServiceTests` for the [six mode and backend cases](portable-services.md#choose-a-mode). To check a deployment, save the public JSON bodies from SDK discovery and coordinator discovery as `capabilities.json` and `catalog.json` outside the checkout. Use sanitized responses without headers, credentials or private input. In the validation environment run this from the Protocol root with the two file paths.

```sh
PYTHONPATH=tests python - /path/to/capabilities.json /path/to/catalog.json <<'PY'
import json
import sys
from pathlib import Path
from test_contracts import PREVIEW_URI, check, check_portable_forms

caps, catalog = (json.loads(Path(path).read_text()) for path in sys.argv[1:])
check(caps, "schemas/service-capability.schema.json")
check_portable_forms(caps)
check(catalog, "#/components/schemas/Catalog", PREVIEW_URI)
for item in catalog["services"]:
    if "service_profile" in item:
        check_portable_forms(item)
        profile = item["service_profile"]
        print(item["id"], profile["mode"], profile["backend"])
PY
```

The extra form checks compare title and input schema and check required names, unique actions, bounds, enum values and defaults. Compare the selected registration's profile to the SDK response. Verify cancellation, interaction denial, worker feedback and exclusive replay with the [runtime probes](portable-services.md#verify-the-six-cases). Keep the live preview on Spooltail and use separate disposable state for RabbitMQ with Redis.

## Check an interactive service

The offline suite validates message shapes and the [translation trace](trace.md#follow-an-interactive-task). To check runtime behavior, use a test registration advertising `relayna.interactions.v1` and fresh synthetic tasks. The pinned echo stack makes no such guarantee. Save the task's event cursor before each probe so a fast worker cannot hide feedback behind a later status.

| Probe | Expected evidence |
| --- | --- |
| Send the same interaction through both authorized Gateway paths. Retry once more after sealing. | All three `202` receipts agree, including the offset. History shows one decision for that ID. |
| Change the input on a retained ID, then try a new ID after the seal. | Both requests return `409`. Neither changes the task. |
| Omit `question_id` on an answer or send a string for `approved`. | The service returns `422` before durable receipt. |
| Submit well-formed answers with an expired or mismatched question or stale revision while intake is open. | For each received interaction, replay shows `rejected` feedback at the unchanged revision. The current question remains undecided. |
| Reuse an interaction ID on a different authorized task. Try a registration without a grant. | The second task has its own decision. The unauthorized request is denied on both Gateway paths. |
| Race an interaction with completion and resume SSE from the saved cursor. | A received action has feedback before the terminal event. If the seal wins, a new action conflicts. The SSE status sequence matches retained history after that cursor. |

## Check streaming and workflow behavior

Use synthetic inputs on a deployment advertising the relevant features. The offline checks compare wire examples. Runtime checks also need the worker, Gateway and coordinator.

| Probe | Expected evidence |
| --- | --- |
| Edit during a partial and cancel during its replacement. | Compare with the `superseded` SDK stream. The old provider stream closes, old chunks stop after applied feedback and no incomplete version has usage. If cancellation wins, replay ends at one `cancelled`. |
| Restore, Finish and replay the [translation](trace.md#restore-a-published-translation). | The repeated content revision has identical measurements in history, SSE and latest status. Both authorized Gateway aliases show one row per measured version. Missing usage contributes no row. |
| Connect twice to the [coordinator](https://github.com/Relayna/relayna-protocol/blob/main/contracts/preview/README.md) and try a different session. | Reconnect returns the latest full detail. A different session cannot read it. Idle expiry still occurs with an open stream. Explicit resume refreshes tasks without duplicate submissions. |
| Run parallel searches and rerun one while the join waits for Finish. | Only the edited branch and join advance generations. The old join stays in history and cannot release downstream work. The replacement needs its own Finish. |
| Cancel a graph during execution. Try a cycle or external-effect registration in a new graph. | Active tasks receive cancellation, no pending nodes start and invalid graphs launch no tasks. |

## Run the repository checks

For [CI](https://github.com/Relayna/relayna-protocol/blob/main/.github/workflows/contracts.yml) parity on formatting, lint and coverage, have Docker Compose v2 or compatible and Helm on your path. Without them the corresponding rendering checks can skip. These checks render manifests without starting a stack.

```sh
docker compose version
helm version --short
python -m pip install -r tests/requirements-ci.txt
python -m ruff format --check deploy tests
python -m ruff check deploy tests
python -m coverage run --branch --source=deploy -m unittest discover -s tests -v
python -m coverage xml
python -m coverage report --fail-under=45
```

At the captured revision expect 21 passing tests with both tools available. The 45% coverage threshold applies to the Python deployment scripts. The workflow also runs Bandit, zizmor and pip-audit on pushes, pull requests and a weekly schedule.

## Build and preview the site

From the same root and virtual environment, run the strict build first. Use an available loopback port for preview.

```sh
python -m pip install -r requirements-docs.txt
python -m mkdocs build --strict
python -m mkdocs serve --dev-addr 127.0.0.1:22874
```

Expect `site/index.html` and a successful strict build. Material may print a separate lifecycle notice. Open `http://127.0.0.1:22874/`, search for `status-r9` and follow the trace. Press Ctrl+C to stop the server and run `deactivate` to leave the virtual environment.
