# Reproduce the Protocol compatibility stack

For the current installation and profiles, start with [Relayna Deploy](https://github.com/Relayna/relayna-deploy). [Relayna Examples](https://github.com/Relayna/relayna-examples) supplies task clients and worker integrations. The steps below run the compatibility fixture kept with Protocol.

For a check without containers or credentials, [validate the fixtures](validation.md) first. Run all commands below from the Protocol root unless a step names another checkout. Use Python 3.12 or later, Docker with Buildx and Compose v2 or compatible, and Git with both SSH and HTTPS access to the [pinned repositories](components.md). Gateway and Studio listen on loopback. SDK, Spooltail, Postgres, and Redis are reached over the Compose network.

## Start with Compose

Use a private local Docker context and a fresh checkout. The default project name is `relayna-local`. Stop if it already belongs to another stack, the `relayna-local/*:reference` tags are in use, or ports 18380–18382 are occupied. Check that your shell has no inherited Relayna credentials or image and port overrides. Never point the smoke script at a shared deployment.

The first command creates private development credentials in `deploy/.env` or reuses the existing file. Stop if its origin is unknown. Keep that file and `deploy/.local/` out of logs and screenshots. The build fetches pinned sources and loads five images into Docker.

```sh
python3 deploy/build.py --init-env
python3 deploy/build.py
docker compose --env-file deploy/.env -f deploy/compose.yaml --profile studio up -d --wait --wait-timeout 180
```

Wait for Compose to finish successfully before provisioning the local service. For the core stack omit `--profile studio` and skip the smoke and manual checks here. The smoke requires Studio even with `--baseline`.

```sh
python3 deploy/smoke.py
```

The [smoke script](https://github.com/Relayna/relayna-protocol/blob/main/deploy/smoke.py) registers the SDK with Gateway and Studio using their existing operator APIs, creates a key restricted to the reference service, and stores it in `deploy/.local/reference.key` with mode `0600`. It submits an echo task through Gateway, retries it, checks replay, a conflicting retry and cancellation of unknown and already completed tasks, and compares the terminal result in Studio. On success expect `Reference workflow passed for reference-…` with a fresh task ID. This check does not interrupt a running handler.

Open [local Studio](http://127.0.0.1:18382) and use the operator token from `deploy/.env` to sign in. Look up the emitted task ID in the `reference` service. The Gateway proxy on `127.0.0.1:18380` serves the registered task routes. Its control listener on `127.0.0.1:18381` exposes the local operator API.

## Inspect a task by hand

After a successful Compose smoke, use curl with tracing disabled. This example supplies the saved key through standard input and uses a new ID for an independent task. Stop at the first failed request. If the submission response is lost, keep the original ID and input for a retry.

```sh
base=http://127.0.0.1:18380/services/reference
reference_request() {
  printf 'Authorization: Bearer %s\n' "$(cat deploy/.local/reference.key)" |
    curl -q -fsS --noproxy '*' --max-time 30 -H @- "$@"
}
reference_request "$base/relayna/capabilities"
```

Confirm the Spooltail topology and task history flag. Then submit one object and read the returned task ID.

```sh
task_id="demo-$(python3 -c 'import uuid; print(uuid.uuid4().hex)')"
reference_request "$base/tasks" -H 'Content-Type: application/json' \
  -d "{\"task_id\":\"$task_id\",\"payload\":{\"number\":21}}"
```

Use the same shell for the reads.

```sh
reference_request -N "$base/events/$task_id"
reference_request "$base/status/$task_id"
reference_request "$base/history/$task_id"
reference_request "$base/tasks/$task_id/usage"
```

Compare the terminal event IDs across SSE, status and history. The native handler returns `{"echo":{"number":21}}` in `result`. A stream timeout calls for a [status check and replay](trace.md#recover-after-a-disconnect). Avoid submitting a second task to recover the result.

Studio can optionally show Gateway request observations when `RELAYNA_STUDIO_GATEWAY_USAGE_TOKEN` is set in `deploy/.env` to a scoped Gateway operator token with `usage:read`. The reference registration is already mapped to the Studio service ID.

## Troubleshoot and stop Compose

- If readiness times out, run `docker compose --env-file deploy/.env -f deploy/compose.yaml --profile studio ps -a`. Check image availability, SDK readiness and the exit status of `studio-migrate`. Avoid dumping rendered environment values.
- If provisioning reports a different policy, registration or existing key, stop. Match the project, database and original private key file before retrying. Keep the Compose and Kubernetes key files separate.
- To stop this local project while retaining Postgres and Spooltail volumes, run the following command. Preserve its matching credentials for the next start.

```sh
docker compose --env-file deploy/.env -f deploy/compose.yaml --profile studio down
```

## Install the Helm chart locally

To check the chart without a cluster, run these commands with Helm. Expect zero lint failures and rendered Kubernetes resources.

```sh
helm lint deploy/helm/relayna
helm template relayna deploy/helm/relayna
```

Use a local single-node Kubernetes cluster with a default StorageClass. Build the same container images and make them available to the node. For the example below, install kind and kubectl. Verify that `kind get clusters` lists your disposable `relayna-dev` cluster and `kubectl --context kind-relayna-dev get nodes` shows the expected node. Stop if the namespace is already in use. Create the local `deploy/.env` as above before loading the images. From a private registry, set the `images` entries in a Helm values override and configure `imagePullSecrets`.

```sh
kind load docker-image --name relayna-dev \
  relayna-local/gateway:reference relayna-local/sdk:reference relayna-local/spooltail:reference \
  relayna-local/studio-backend:reference relayna-local/studio:reference

kubectl --context kind-relayna-dev create namespace relayna-dev
sed -n \
  -e 's/^RELAYNA_DB_PASSWORD=/db-password=/p' \
  -e 's/^RELAYNA_GATEWAY_ADMIN_TOKEN=/gateway-admin-token=/p' \
  -e 's/^RELAYNA_STUDIO_OPERATOR_TOKEN=/studio-operator-token=/p' \
  -e 's/^RELAYNA_STUDIO_GATEWAY_USAGE_TOKEN=/studio-gateway-usage-token=/p' deploy/.env |
  kubectl --context kind-relayna-dev -n relayna-dev create secret generic relayna-local --from-env-file=/dev/stdin

helm upgrade --install relayna deploy/helm/relayna --kube-context kind-relayna-dev \
  -n relayna-dev --wait --timeout 5m
```

The chart uses ClusterIP Services and PVCs for Postgres and Spooltail. Stop Compose before reusing its ports. Start the Gateway forward in the first shell.

```sh
kubectl --context kind-relayna-dev -n relayna-dev port-forward svc/relayna-gateway 18380:8080 18381:8081
```

Forward Studio in a second shell.

```sh
kubectl --context kind-relayna-dev -n relayna-dev port-forward svc/relayna-studio 18382:80
```

When both forwards are listening, run the smoke in a third shell. Use a separate key file for the Kubernetes Gateway database.

```sh
python3 deploy/smoke.py --sdk-upstream http://relayna-sdk:8080 --key-file deploy/.local/helm-reference.key
```

Expect the same smoke result as with Compose. Press Ctrl+C in each forwarding shell when finished. This leaves the local release and persistent data in place. Set `studio.enabled=false` to package the core stack and skip the Studio-dependent smoke.

## Opt in to standalone Cell

The reference containers run the native echo handler. For gVisor execution, install Cell using its Linux or VM setup on the trusted host and build the reference OCI image from the pinned Cell source. Run the SDK reference process on that host with the configured Cell launcher and Unix socket. Keep the SDK API privately reachable from Gateway and Studio and point both service registrations to it. Use the same Spooltail topics, worker group, and cancellation topic as the service you replace. Stop the native SDK worker before switching the handler.

The host process reads `RELAYNA_CELL_TASK_LAUNCHER`, `RELAYNA_CELL_IMAGE`, `RELAYNA_CELL_SOCKET`, and `RELAYNA_CELL_TIMEOUT`. For a host SDK, expose the Compose broker gRPC port only on loopback and set `SPOOLTAIL_TARGET` to that address. In Helm, a local port-forward to the Spooltail service provides the same connection. Use a private host address reachable by Gateway and Studio. Check the Studio capability refresh allowlist before switching. The bundled Compose configuration allows only `sdk` and `gateway` by default.

From the pinned Cell checkout, run `bash scripts/package-standalone.sh arm64` or `bash scripts/package-standalone.sh amd64` for the Linux archive and checksum. The standalone launcher needs access to the Cell operator socket. For scoped inference, follow Cell's operator setup for `--task-inference-config` and set `RELAYNA_CELL_INFERENCE=on` on the SDK reference process. The launcher sends the task and attempt IDs to Cell and reports its sandbox identity through the SDK's task status. [Cell installation and launcher](https://github.com/Relayna/relayna-cell) · [Python SDK reference](https://github.com/Relayna/relayna-sdk/blob/main/docs/spooltail.md)

For a Cell run, [correlate the attempt and Cell IDs](trace.md#correlate-execution-and-usage) before attributing inference to a task. The bundled echo smoke alone cannot verify sandbox isolation or model access.
