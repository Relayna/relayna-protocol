import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from email.message import Message
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError
from urllib.response import addinfourl

from deploy import build, smoke


class BuildTests(unittest.TestCase):
    def test_init_env_creates_private_credentials_and_preserves_them(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            with patch.object(build, "DEPLOY", path.parent), redirect_stdout(io.StringIO()):
                build.init_env()
                original = path.read_text(encoding="utf-8")
                build.init_env()

            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_text(encoding="utf-8"), original)
            values = dict(line.split("=", 1) for line in original.splitlines())
            self.assertRegex(values["RELAYNA_DB_PASSWORD"], r"^[a-f0-9]{48}$")
            for name in ("RELAYNA_GATEWAY_ADMIN_TOKEN", "RELAYNA_STUDIO_OPERATOR_TOKEN"):
                self.assertRegex(values[name], r"^op_live_[a-f0-9]{48}$")

    def test_checkout_rejects_a_revision_that_isnt_a_full_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "sdk"
            source = {"repository": "example.git", "commit": "main"}

            with self.assertRaisesRegex(ValueError, "Expected a full Git commit"):
                build.checkout(target, source)

            self.assertFalse(target.exists())

    def test_sdk_build_uses_pinned_sdk_and_spooltail_contexts(self):
        lock = build.DEPLOY / "sources.json"
        sources = json.loads(lock.read_text(encoding="utf-8"))
        with (
            patch.object(build, "checkout") as checkout,
            patch.object(build, "run") as run,
            patch.dict(build.os.environ, {"RELAYNA_SDK_IMAGE": "local/sdk:test"}),
        ):
            build.build(["sdk"], lock)

        sdk, spooltail = (call.args[0] for call in checkout.call_args_list)
        self.assertEqual(checkout.call_args_list[0].args, (sdk, sources["sdk"]))
        self.assertEqual(checkout.call_args_list[1].args, (spooltail, sources["spooltail"]))
        self.assertEqual((sdk.name, spooltail.name), ("sdk", "spooltail"))
        run.assert_called_once_with(
            "docker",
            "buildx",
            "build",
            "--load",
            "-t",
            "local/sdk:test",
            "-f",
            str(build.DEPLOY / "Dockerfile.reference"),
            "--label",
            f"org.opencontainers.image.source={sources['sdk']['repository']}",
            "--label",
            f"org.opencontainers.image.revision={sources['sdk']['commit']}",
            "--build-context",
            f"sdk={sdk}",
            "--build-context",
            f"spooltail={spooltail}",
            "--label",
            f"org.relayna.spooltail.revision={sources['spooltail']['commit']}",
            str(build.DEPLOY),
        )

    def test_checkout_fetches_and_checks_out_the_locked_revision(self):
        source = {"repository": "example.git", "commit": "1" * 40}
        with tempfile.TemporaryDirectory() as directory, patch.object(build, "run") as run:
            target = Path(directory) / "sdk"
            build.checkout(target, source)
            self.assertTrue(target.is_dir())

        self.assertEqual(
            run.call_args_list,
            [
                call("git", "init", "-q", cwd=target),
                call("git", "fetch", "-q", "--depth=1", "example.git", source["commit"], cwd=target),
                call("git", "checkout", "-q", "--detach", source["commit"], cwd=target),
            ],
        )


class SmokeTests(unittest.TestCase):
    def test_request_decodes_expected_http_errors_and_sends_credentials(self):
        url = "http://gateway/tasks"
        headers = Message()
        headers["Content-Type"] = "application/json"
        error = HTTPError(url, 409, "Conflict", headers, io.BytesIO(b'{"detail": "conflict"}'))
        with patch.object(smoke, "urlopen", side_effect=error) as urlopen:
            result = smoke.request(
                "http://gateway", "/tasks", token="test-token", payload={}, method="POST", expected=409
            )

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, url)
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
        self.assertEqual(request.get_header("Content-type"), "application/json")
        self.assertEqual(json.loads(request.data), {})
        self.assertEqual(result, {"detail": "conflict"})

    def test_request_requires_an_http_endpoint(self):
        with (
            patch.object(smoke, "urlopen") as urlopen,
            self.assertRaisesRegex(ValueError, "must use HTTP or HTTPS"),
        ):
            smoke.request("custom://gateway", "/ready")
        urlopen.assert_not_called()

    def test_request_handles_empty_and_event_stream_responses(self):
        url = "https://gateway/events"
        headers = Message()
        headers["Content-Type"] = "text/event-stream"
        event = "event: ready\ndata: {}\n\n"

        for status, body, expected in ((204, b"", None), (200, event.encode(), event)):
            with self.subTest(status=status):
                response = addinfourl(io.BytesIO(body), headers, url, status)
                with patch.object(smoke, "urlopen", return_value=response):
                    self.assertEqual(smoke.request("https://gateway", "/events", expected=status), expected)

    def test_request_rejects_unexpected_status_codes(self):
        url = "https://gateway/ready"
        response = addinfourl(io.BytesIO(), Message(), url, 503)
        with (
            patch.object(smoke, "urlopen", return_value=response),
            self.assertRaisesRegex(RuntimeError, "returned HTTP 503, expected 200"),
        ):
            smoke.request("https://gateway", "/ready")

    def test_until_ready_retries_transient_network_errors(self):
        with (
            patch.object(smoke, "request", side_effect=[OSError("not ready"), None]) as request,
            patch.object(smoke.time, "sleep") as sleep,
        ):
            smoke.until_ready("http://gateway", "/ready")

        self.assertEqual(request.call_count, 2)
        request.assert_called_with("http://gateway", "/ready")
        sleep.assert_called_once_with(1)

    def test_parse_sse_keeps_event_ids_and_ignores_heartbeats(self):
        stream = ': heartbeat\n\nevent: ready\ndata: {}\n\nevent: status\nid: event-1\ndata: {"status":"completed"}\n\n'
        self.assertEqual(smoke.parse_sse(stream), [("ready", None, {}), ("status", "event-1", {"status": "completed"})])

    def test_studio_registration_discovers_capabilities(self):
        studio = "http://studio"
        upstream = "http://sdk:8080"
        flags = ["spooltail.task_history.v1"]
        services = {"services": []}
        model = {"base_url": upstream, "auth_mode": "internal_network"}
        refreshed = {"capabilities": {"feature_flags": flags}}

        with patch.object(smoke, "request", side_effect=[services, model, refreshed]) as request:
            self.assertEqual(smoke.register_studio(studio, "test-token", upstream), flags)

        self.assertEqual(
            request.call_args_list,
            [
                call(studio, "/studio/services", token="test-token"),
                call(
                    studio,
                    "/studio/services",
                    token="test-token",
                    method="POST",
                    expected=201,
                    payload={
                        "service_id": "reference",
                        "name": "Relayna local reference",
                        "base_url": upstream,
                        "environment": "local",
                        "auth_mode": "internal_network",
                    },
                ),
                call(studio, "/studio/services/reference/refresh", token="test-token", method="POST"),
            ],
        )
