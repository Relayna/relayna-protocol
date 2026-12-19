# Check version compatibility

## Contract collection 1.2.0

The SDK and Gateway OpenAPI documents identify the collection in `info.version`.
The coordinator document is a separate `1.1.0-preview` API. Existing tasks and
statuses keep `spec_version: "1.0"`. Neither a document version nor a broker
name grants access to an operation. Read discovery for the selected service
and check the caller's grants. Legacy services without a portable profile
can continue using the original task routes.

## Download the contracts

Use the [v1.2.0 release](https://github.com/Relayna/relayna-protocol/releases/tag/v1.2.0)
for a fixed copy of the SDK and Gateway OpenAPI documents, JSON Schemas
and [Bridge examples](bridge.md). From an empty directory, download
the ZIP and verify its checksum before extracting it.

```sh
base=https://github.com/Relayna/relayna-protocol/releases/download/v1.2.0
curl -fLO "$base/relayna-contracts-1.2.0.zip"
curl -fLO "$base/SHA256SUMS"
shasum -a 256 -c SHA256SUMS
unzip relayna-contracts-1.2.0.zip
```

Keep the files under `contracts/v1.0/` together for relative references.
The [source tree](https://github.com/Relayna/relayna-protocol/tree/v1.2.0)
also contains the guides, tests, coordinator preview and deployment fixture.

## Identify the version you are testing

The Git tag `v1.2.0` selects the collection. **v1.0** names the single-task contract directory. Record the tag or commit with the directory you validate. Component releases advance independently.

| Value | What it tells you |
| --- | --- |
| `spec_version: "1.0"` | Wire semantics of a task or status envelope. OpenAPI's `3.1.1` and JSON Schema's Draft 2020-12 identify document formats. |
| `relayna_version` | SDK version reported by the running service. The OpenAPI example value is illustrative. |
| `feature_flags` and `supported_routes` | Operations the SDK advertises for this service. Caller grants still apply. |
| [`deploy/sources.json`](https://github.com/Relayna/relayna-protocol/blob/main/deploy/sources.json) | Five source revisions for the compatibility fixture. A newer tag in one component does not establish compatibility with the other four. |

From the Protocol root with Git and Python 3.12, record the checkout and read the pins before building.

```sh
git rev-parse HEAD
python3 -m json.tool deploy/sources.json
```

Expect the Protocol SHA followed by repository and commit pairs for Gateway, SDK, Studio, Spooltail and Cell. Review local changes as well. Stop if a pin differs from the set you intended to test.

## Discover the service

Read `GET /relayna/capabilities` from the SDK or use the authorized Gateway registration prefix. For the [local compatibility fixture](quickstart.md#inspect-a-task-by-hand) the prefix is `/services/reference`. Check for `topology_kind: spooltail`, `service_metadata.compatibility: capabilities_v1` and the relevant route IDs. Confirm the operation's flag before relying on it.

| Feature flag | Enabled behavior |
| --- | --- |
| `relayna.service.v1` | Validate the [portable service profile](portable-services.md) and require its backend to match `topology_kind`. |
| `relayna.bridge.v1` | Optional with top-level `bridge` version `"1.0"` and boolean `streaming` on portable standard or interactive text services. SDK 1.19.0 omits the pair. |
| `relayna.task_history.v1` | Task history and exclusive event replay on either portable backend. |
| `relayna.cancel.v1` | Graceful cancellation when the portable profile also declares `cancellation: true`. |
| `spooltail.task_history.v1` | Task-scoped history at `GET /history/{task_id}`. The older query-based `GET /history` has a separate contract. |
| `spooltail.cancel.v1` | Durable cancellation intent. Only enable with a broker that supports atomic settlement as `cancelled`. |
| `spooltail.broker.v1` | Broker-wide counters at the SDK's `GET /relayna/broker`. The version can be absent. |
| `relayna.interactions.v1` | The top-level `interaction` descriptor has version `"1.0"`. Send [task actions](trace.md#follow-an-interactive-task) to `POST /tasks/{task_id}/interactions` and follow worker feedback through status replay. |
| `relayna.conversation.v1` | Requires the interactive profile plus `conversation.version: "1.0"`. Use the existing interaction route for advertised messages and restores. [Trace published content](trace.md#restore-a-published-translation) through history and SSE. |

When discovery fails, check registration and access before proceeding. If an optional flag is absent, skip that operation. An older client can still use the supported submission and read routes. Legacy RabbitMQ, Redis and alias contracts remain independent. A backend name alone cannot establish portable support.

## Review a proposed change

- Add optional fields to extensible envelopes only when an older reader can safely ignore them. Omit unset optional fields when producing a canonical envelope.
- Check the exact schema at each boundary. HTTP submissions and acceptance bodies reject unknown fields. A valid work record can be an invalid request.
- Version a new required field, a change in meaning or different replay semantics separately. For example, returning the cursor event again would break exclusive resume even if every event still validated.
- Run the [fixture suite](validation.md) and check the [task trace](trace.md) before adopting a new source set. Validate runtime behavior with the owners of the affected services.

## Component releases

The component repositories each own their release channel. The development stack selects a compatible set, and GitHub access follows the existing access policies for each component.

| Component | Channel | Selection |
| --- | --- | --- |
| Protocol | [Protocol releases](https://github.com/Relayna/relayna-protocol/releases) | Pin the collection tag or commit and select the task profile by directory. |
| Gateway | [Gateway releases](https://github.com/Relayna/relayna-gateway/releases) | Use the source revision or an OCI manifest digest from the existing Gateway registry. |
| Python SDK | [SDK releases](https://github.com/Relayna/relayna-sdk/releases) | Use the selected SDK package and matching reference app. |
| Studio | [Studio releases](https://github.com/Relayna/relayna-studio/releases) | Use the paired Studio backend and frontend artifacts. Both images build from the pinned Studio revision. The backend resolves the SDK from its own lockfile. |
| Spooltail | [Broker and Python client releases](https://github.com/Relayna/relayna-spooltail/releases) | Select the broker separately from its portable Python wheel. The reference build uses the portable package at the recorded broker source revision. Cancellation requires a broker with atomic `cancelled` support. |
| Cell | [Cell releases](https://github.com/Relayna/relayna-cell/releases) | Install the standalone launcher and reference OCI image from the recorded source revision or use a compatible release. |

The independent release workflow uses `sdk-vX.Y.Z` for the SDK and `studio-vX.Y.Z` for Studio. Earlier combined releases are in the [original release archive](https://github.com/Relayna/relayna/releases). Cell uses `cell-vX.Y.Z` for its standalone Linux archives and publishes separate AMD64 and ARM64 checksums. The reference source lock records one compatible set of source revisions.

## Reproduce a selection

[Relayna Deploy](https://github.com/Relayna/relayna-deploy) maintains the shared installers and their source lock. The local lock pins Protocol's bundled compatibility fixture.

`deploy/sources.json` records full SHA-1 commit IDs. `python3 deploy/build.py --lock <file>` accepts a reviewed replacement lock with the same structure. The builder fetches the revisions needed for the selected images and labels the resulting images with their provenance. Gateway and Studio use their upstream Dockerfiles. To redeploy the exact binaries later, retain image IDs for local builds or OCI manifest digests for registry artifacts. Source builds may use upstream base tags and package mirrors. Record an image digest to reproduce the resulting artifact byte for byte.

Set `RELAYNA_GATEWAY_IMAGE`, `RELAYNA_SDK_IMAGE`, `RELAYNA_SPOOLTAIL_IMAGE`, `RELAYNA_STUDIO_BACKEND_IMAGE`, and `RELAYNA_STUDIO_IMAGE` in `deploy/.env` to preexisting local tags or `repository@sha256:…` refs for Compose. Pull digest references with your existing registry access before starting the stack. For Helm, set the matching entries under `images` in a values file.

From the Protocol root after a default build, archive the local images and record the checksum. Use an empty destination and keep the checksum separately.

```sh
docker image save -o relayna-reference.tar \
  relayna-local/gateway:reference relayna-local/sdk:reference relayna-local/spooltail:reference \
  relayna-local/studio-backend:reference relayna-local/studio:reference
shasum -a 256 relayna-reference.tar
```

On a machine with the same image architecture, run `shasum -a 256 relayna-reference.tar` in the archive directory and compare it with the recorded checksum. Stop on a mismatch or if the destination already uses these tags for different images. To restore the verified archive, run

```sh
docker image load -i relayna-reference.tar
```

For a previously downloaded wheel or launcher, keep the component's version, expected SHA-256, and target OS/architecture together. Compare the checksum before installation. Set `SPOOLTAIL_BROKER_VERSION` in Compose or `broker.version` in Helm to match the selected broker. The capability flags advertised by the service describe which routes are enabled.
