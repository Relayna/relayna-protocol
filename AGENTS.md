# Relayna Protocol

This repository defines the shared task contract. Start with the
[v1.0 profile](contracts/v1.0/README.md). Its version is independent of
component releases. Implement runtime behavior in the owning service.

## Keep consumers compatible

- Check the SDK and Gateway OpenAPI documents alongside the JSON Schemas
  in `contracts/v1.0/`. Follow [one task](docs/trace.md) across submission,
  status, history and replay. Acceptance alone does not establish completion.
- Preserve the meaning of existing fields, IDs and cursors. For a breaking
  change, explain versioning and migration before editing the contract.
  Update examples and test both accepted and rejected payloads.
- `deploy/sources.json` pins the compatibility fixture. Change it only when
  intentionally testing a different component set.

## Verify

Run the contract suite from the root with Python 3.12 and uv.

```sh
uv run --no-project --python 3.12 --with-requirements tests/requirements.txt python -m unittest discover -s tests -p 'test_contracts.py'
```

Use [validation](docs/validation.md) for deployment checks and the full CI suite.
