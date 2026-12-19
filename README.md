# Relayna Protocol

**[Contract collection 1.2.0](https://github.com/Relayna/relayna-protocol/releases/tag/v1.2.0)** · [Changelog](CHANGELOG.md) · [Version compatibility](docs/components.md)

Relayna Protocol defines how a client submits one task, how a worker reports its outcome, and how readers resume a task's history. This repository contains the **v1.0 single-task profile**, its JSON Schemas and OpenAPI documents, and executable compatibility checks.

[Guide index](docs/index.md) · [Documentation site](https://relayna.github.io/relayna-protocol/) · [Trace one task](docs/trace.md) · [Validate fixtures](docs/validation.md) · [Wire specification](contracts/v1.0/README.md) · [Relayna ecosystem](https://github.com/Relayna/relayna)

[![The example task-42 moves from submission to durable work, processing and completion. The client resumes after status-r9 to read status-h3.](docs/architecture.svg)](docs/architecture.svg)

A `202` confirms publication. Read the terminal status for the result. [Follow the IDs in this example](docs/trace.md) across the SDK, Spooltail, Studio, optional Cell execution and Gateway usage.

## Use collection 1.2.0

Download [the contract ZIP](https://github.com/Relayna/relayna-protocol/releases/download/v1.2.0/relayna-contracts-1.2.0.zip) for the SDK and Gateway OpenAPI documents, JSON Schemas and Bridge examples. Keep `contracts/v1.0/` together so references resolve offline. For the guides and test suite, use the [tagged source](https://github.com/Relayna/relayna-protocol/tree/v1.2.0).

[Bridge](docs/bridge.md) adds optional progress, streamed text, failure codes and separately authorized WebSocket and MCP Tasks bindings. Existing clients can continue using ordinary status and replay with `spec_version: "1.0"`.

## Check a checkout

From the repository root in a POSIX shell, use Git and Python 3.12 or newer with `venv` and pip. The commands use Python 3.12 as in CI. After dependency installation, the checks run offline without credentials or containers. Keep this shell open for the walkthrough.

```sh
work=$(mktemp -d)
python3.12 -m venv "$work/venv"
. "$work/venv/bin/activate"
python -m pip install -r tests/requirements.txt
git rev-parse --short=12 HEAD
python --version
python -m unittest discover -s tests -p 'test_contracts.py'
```

At `v1.2.0`, expect 39 contract tests and `OK`. To check a running SDK on both portable backends, follow [live Bridge validation](docs/validation.md#validate-bridge-on-both-backends).

## Choose a starting point

| Goal | Start here |
| --- | --- |
| Build or migrate standard, interactive and conversational services on Spooltail or RabbitMQ with Redis | [Portable services guide](docs/portable-services.md) and [discovery rules](contracts/v1.0/README.md#portable-services) |
| Follow public Bridge progress, reconcile effects or connect an agent | [Bridge integration guide](docs/bridge.md) and [versioned examples](contracts/v1.0/examples/bridge-1.2.0.json) |
| Implement submission, status, history or SSE | [SDK service OpenAPI](contracts/v1.0/openapi.yaml) and [trace a task](docs/trace.md) |
| Add opt-in questions, approvals or custom actions | [Interactive task contract](contracts/v1.0/README.md#interactive-tasks) and [translation trace](docs/trace.md#follow-an-interactive-task) |
| Support messages, streaming, restore and per-version usage | [Conversational services](contracts/v1.0/README.md#conversational-services) |
| Follow conversation events and rerun workflow branches | [Deploy coordinator preview](contracts/preview/README.md) |
| Read scoped usage or correlate a sandbox | [Gateway usage OpenAPI](contracts/v1.0/gateway.openapi.yaml) and [observation schemas](contracts/v1.0/schemas/observations.schema.json) |
| Decide which features are safe to call | [Profiles and owners](docs/index.md) and [version compatibility](docs/components.md) |
| Diagnose an example or a failing check | [Validation guide](docs/validation.md) and [test harness](tests/test_contracts.py) |
| Run a service | [Relayna Deploy](https://github.com/Relayna/relayna-deploy) and [Relayna Examples](https://github.com/Relayna/relayna-examples) |
| Reproduce this repository's pinned stack | [Compatibility quickstart](docs/quickstart.md) and [source lock](deploy/sources.json) |

## Build the documentation

From the root with the environment above active, install the docs tools and build the searchable Material site into `site/`.

```sh
python -m pip install -r requirements-docs.txt
python -m mkdocs build --strict
```

Expect a zero exit status and `site/index.html`. See [validation and troubleshooting](docs/validation.md) for the full CI checks and local preview.
