# relayna-protocol

Establish transport-independent contracts before implementing more integrations

## Core architecture

Relayna Protocol is the shared specification for the Relayna ecosystem.

![Relayna Protocol defines versioned Protobuf, JSON Schema, and OpenAPI contracts shared by Gateway (Rust), SDK (Python), Spooltail (Rust), Cell (Go), and Studio (Python and TypeScript).](docs/architecture.svg)

## Protocol v1.0

The single-task profile specifies how Gateway, the Python SDK, Spooltail, and Studio exchange tasks, status, and results, with optional Cell execution correlation. Start with the [protocol guide](contracts/v1.0/README.md) or the [SDK service OpenAPI document](contracts/v1.0/openapi.yaml).

## Run Relayna locally

[Relayna Deploy](https://github.com/Relayna/relayna-deploy) provides Compose, Helm, and deployment profiles. [Relayna Examples](https://github.com/Relayna/relayna-examples) shows how to submit a task, run a worker, and execute a workload in Cell. Use the [compatibility quickstart](docs/quickstart.md) to reproduce the deployment fixture bundled with this specification.

Build the documentation portal locally with `uvx --from mkdocs==1.6.1 mkdocs build --strict`.

## Verify the contracts

Run the contract checks with Python 3.12 or newer. The dependencies are for verification in a development environment.

```sh
python -m pip install -r tests/requirements.txt
python -m unittest discover -s tests -v
```

To run the formatting, linting, and coverage checks used by GitHub Actions, install the CI dependencies. Docker Compose and Helm enable the deployment rendering tests.

```sh
python -m pip install -r tests/requirements-ci.txt
python -m ruff format --check deploy tests
python -m ruff check deploy tests
python -m coverage run --branch --source=deploy -m unittest discover -s tests -v
python -m coverage report --fail-under=45
```

GitHub Actions publishes a coverage summary and a downloadable XML report for the Python deployment scripts. The security job scans the Python deployment code, GitHub Actions workflows, and direct and transitive Python CI dependencies. It runs on pushes, pull requests, and a weekly schedule.
