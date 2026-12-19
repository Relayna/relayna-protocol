# Relayna Protocol changelog

## 1.2.0 - 2026-12-20

[Release v1.2.0](https://github.com/Relayna/relayna-protocol/releases/tag/v1.2.0) adds optional Bridge support to the 1.1.0 collection. Existing producers and readers can keep using `spec_version: "1.0"` and the same task IDs and cursors.

- Define optional [Bridge status metadata](contracts/v1.0/README.md#bridge-status) for public progress, incremental text and safe failures. Treat `completed.result.text` as authoritative and stop automatic resubmission on `outcome_unknown`.
- Allow portable text services to advertise [Bridge support](contracts/v1.0/README.md#discover-bridge-support) without changing the closed service profile or requiring markers on existing services.
- Specify the optional [status WebSocket](contracts/v1.0/README.md#status-over-websocket) and its shared exclusive history and SSE cursor.
- Document the separately authorized [MCP Tasks binding](contracts/v1.0/README.md#mcp-tasks-for-agents), owner checks, polling and cooperative cancellation.
- Add [versioned report and approval traces](contracts/v1.0/examples/bridge-1.2.0.json) and an [optional live probe](docs/validation.md#validate-bridge-on-both-backends) for RabbitMQ with Redis and Spooltail. The deployment pins and coordinator preview stay unchanged.

**SDK compatibility.** SDK 1.19.0 omits interaction revisions after approval and denial. Use a corrected producer for interactive effects. The [Bridge guide](docs/bridge.md) covers discovery, replay and the two approval outcomes.

## 1.1.0 - 2026-12-17

- Describe the [portable service capabilities](docs/portable-services.md) for standard, interactive and conversational workers on both Spooltail and RabbitMQ with Redis. Include six discovery examples and form validation rules.
- Define feedback receipts, revision checks, questions, approval, streaming partials, restore and per-revision usage in the [SDK](contracts/v1.0/openapi.yaml) and [Gateway](contracts/v1.0/gateway.openapi.yaml) documents.
- Add a separate [coordinator preview](contracts/preview/coordinator.openapi.yaml) for session events, workflow graphs, reruns and cancellation.
- Keep the [v1.0 envelope](contracts/v1.0/README.md), IDs and replay cursors compatible. Clients opt in through service discovery. The pinned compatibility deployment is unchanged.
