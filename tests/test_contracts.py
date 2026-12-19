import json
import unittest
from graphlib import TopologicalSorter
from pathlib import Path
from urllib.parse import urljoin

from jsonschema import Draft202012Validator, FormatChecker, ValidationError
from openapi_spec_validator import validate as validate_openapi
from openapi_spec_validator.readers import read_from_filename
from referencing import Registry
from referencing.jsonschema import DRAFT202012

from deploy.smoke import parse_sse

CONTRACT = Path(__file__).resolve().parents[1] / "contracts" / "v1.0"
OPENAPI, OPENAPI_URI = read_from_filename(str(CONTRACT / "openapi.yaml"))
GATEWAY_OPENAPI, GATEWAY_URI = read_from_filename(str(CONTRACT / "gateway.openapi.yaml"))
PREVIEW, PREVIEW_URI = read_from_filename(str(CONTRACT.parent / "preview" / "coordinator.openapi.yaml"))
SCHEMAS = {
    path.name: json.loads(path.read_text(encoding="utf-8")) for path in (CONTRACT / "schemas").glob("*.schema.json")
}
TASK_SCHEMA = "task-envelope.schema.json"
STATUS_SCHEMA = "status-event.schema.json"
INTERACTION_PATH = "/tasks/{task_id}/interactions"
REGISTRY = (
    Registry()
    .with_resources(
        ((CONTRACT / "schemas" / name).as_uri(), DRAFT202012.create_resource(schema))
        for name, schema in SCHEMAS.items()
    )
    .with_resources(
        (uri, DRAFT202012.create_resource(document))
        for uri, document in ((OPENAPI_URI, OPENAPI), (GATEWAY_URI, GATEWAY_OPENAPI), (PREVIEW_URI, PREVIEW))
    )
)


def check(instance, ref, base_uri=OPENAPI_URI):
    # Python accepts non-finite floats that cannot appear in a JSON document.
    json.dumps(instance, allow_nan=False)
    validator = Draft202012Validator(
        {"$ref": urljoin(base_uri, ref)},
        registry=REGISTRY,
        format_checker=FormatChecker(),
    )
    validator.validate(instance)


def sdk_examples(path):
    return OPENAPI["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]["examples"]


def without(record, field):
    return {key: value for key, value in record.items() if key != field}


class ContractTests(unittest.TestCase):
    def test_documents_and_transport_examples(self):
        validate_openapi(OPENAPI, base_uri=OPENAPI_URI)
        validate_openapi(GATEWAY_OPENAPI, base_uri=GATEWAY_URI)
        validate_openapi(PREVIEW, base_uri=PREVIEW_URI)
        for name, schema in SCHEMAS.items():
            with self.subTest(schema=name):
                Draft202012Validator.check_schema(schema)
                for example in schema.get("examples", []):
                    check(example, (CONTRACT / "schemas" / name).as_uri())

        check(
            SCHEMAS[TASK_SCHEMA]["examples"][0],
            "schemas/task-envelope.schema.json#/$defs/spooltailWorkRecord",
        )

    def test_http_json_examples(self):
        for document, uri in ((OPENAPI, OPENAPI_URI), (GATEWAY_OPENAPI, GATEWAY_URI), (PREVIEW, PREVIEW_URI)):
            with self.subTest(document=uri):
                self.check_json_examples(document, uri)
                for section in ("requestBodies", "responses"):
                    for name, component in document["components"].get(section, {}).items():
                        media = component.get("content", {}).get("application/json", {})
                        if "example" in media:
                            with self.subTest(component=name):
                                check(media["example"], media["schema"]["$ref"], uri)

    def check_json_examples(self, document, uri):
        for path, methods in document["paths"].items():
            for method in ("get", "post"):
                if method not in methods:
                    continue
                operation = methods[method]
                contents = list(operation["responses"].items())
                if "requestBody" in operation:
                    contents.append(("request", operation["requestBody"]))

                for label, content in contents:
                    media = content.get("content", {}).get("application/json")
                    if media is None:
                        continue
                    with self.subTest(path=path, method=method, message=label):
                        examples = (
                            [media["example"]]
                            if "example" in media
                            else [example["value"] for example in media["examples"].values()]
                        )
                        for example in examples:
                            check(example, media["schema"]["$ref"], uri)
                            if path == "/status/{task_id}" and label == "200":
                                self.assertEqual(example["task_id"], example["event"]["task_id"])
                            if path == "/history/{task_id}" and label == "200":
                                self.assertEqual(example["count"], len(example["events"]))
                                for event in example["events"]:
                                    self.assertEqual(example["task_id"], event["task_id"])

    def test_sse_examples(self):
        media = OPENAPI["paths"]["/events/{task_id}"]["get"]["responses"]["200"]["content"]["text/event-stream"]
        event_types = media["x-relayna-sse-events"]
        streams = {}
        for name, example in media["examples"].items():
            with self.subTest(stream=name):
                stream = example["value"]
                self.assertTrue(stream.endswith("\n\n"), "The last SSE frame must be dispatched")
                messages = []
                for frame in stream.strip("\n").split("\n\n"):
                    fields = dict(line.split(": ", 1) for line in frame.splitlines())
                    kind = fields["event"]
                    data = json.loads(fields["data"])
                    event_type = event_types[kind]
                    check(data, event_type["dataSchema"]["$ref"])
                    if "idFrom" in event_type:
                        self.assertEqual(fields["id"], data[event_type["idFrom"]])
                    else:
                        self.assertNotIn("id", fields)
                    messages.append((kind, data))
                streams[name] = messages

        self.assertEqual([kind for kind, _ in streams["status"]], ["ready", "status", "status"])
        for name in ("report", "review"):
            events = sdk_examples("/history/{task_id}")[name]["value"]["events"]
            self.assertEqual(streams[name], [("ready", {}), *(("status", event) for event in events[1:])])
        self.assertEqual([kind for kind, _ in streams["gap"]], ["gap"])
        first_event = streams["status"][1][1]
        last_event = streams["status"][-1][1]
        self.assertEqual(streams["gap"][0][1]["earliest_event_id"], first_event["event_id"])
        self.assertEqual(first_event["task_id"], last_event["task_id"])
        self.assertNotEqual(first_event["event_id"], last_event["event_id"])
        self.assertEqual(last_event["status"], "completed")
        latest = OPENAPI["paths"]["/status/{task_id}"]["get"]["responses"]["200"]["content"]["application/json"]
        self.assertEqual(last_event, latest["example"]["event"])
        history = sdk_examples("/history/{task_id}")["translation"]["value"]["events"]
        self.assertEqual(history[1]["event_id"], "status-x")
        self.assertEqual(streams["translation"], [("ready", {}), *(("status", event) for event in history[2:])])
        history = sdk_examples("/history/{task_id}")["conversation"]["value"]["events"]
        self.assertEqual(history[-3]["event_id"], "draft-h")
        self.assertEqual(streams["conversation"], [("ready", {}), *(("status", event) for event in history[-2:])])
        cancelled = [event for kind, event in streams["superseded"] if kind == "status"]
        self.assertEqual([event["status"] for event in cancelled], ["running", "feedback", "revising", "cancelled"])
        self.assertEqual([event["meta"]["interaction"]["revision"] for event in cancelled], [0, 1, 1, 1])
        for event in cancelled:
            check(event, "#/components/schemas/InteractiveStatusEvent")
            self.assertEqual(event["task_id"], "translate-5")
            self.assertNotIn("revision_usage", event["meta"])
        for part in (cancelled[0], cancelled[2]):
            self.assertEqual(part["meta"]["conversation"], {"partial": True, "sequence": 0})
        self.assertNotIn("result", cancelled[-1])
        check({"earliest_event_id": None}, "#/components/schemas/Gap")
        check({"error": "Status subscription unavailable"}, "#/components/schemas/StreamError")

    def test_gateway_usage_example_and_bounded_cell_observations(self):
        path = "/services/{registration}/tasks/{task_id}/usage"
        response = GATEWAY_OPENAPI["paths"][path]["get"]["responses"]["200"]["content"]["application/json"]
        check(response["example"], response["schema"]["$ref"], GATEWAY_URI)
        event = {
            "event_id": "cell-audit-1",
            "timestamp": "2026-11-27T14:49:37Z",
            "decision": "allow",
        }
        inference = "schemas/observations.schema.json#/$defs/cellInference"
        check({"events": [event], "truncated": False}, inference)
        with self.assertRaises(ValidationError):
            check({"events": [event] * 65, "truncated": False}, inference)
        with self.assertRaises(ValidationError):
            check({"events": [event | {"decision": "pending"}], "truncated": False}, inference)
        with self.assertRaises(ValidationError):
            check({"events": [event | {"reason": "unexpected payload text"}], "truncated": False}, inference)
        terminal = SCHEMAS[STATUS_SCHEMA]["examples"][0]
        cell = terminal["meta"]["cell"] | {"inference": {"events": [event], "truncated": False}}
        check(terminal | {"meta": {"cell": cell}}, "#/components/schemas/StatusEvent")

    def test_submission_rejects_unsafe_ids_and_unversioned_shapes(self):
        valid = {"task_id": "a" + "_-~.0" * 51, "payload": {}}
        ref = "#/components/schemas/TaskSubmission"
        check({**valid, "service": None, "task_type": None, "correlation_id": None}, ref)
        check({**valid, "created_at": "2026-11-27T21:49:35+07:00", "spec_version": "1.0"}, ref)
        invalid = [
            {"payload": {}},
            {"task_id": "task-42"},
            *({**valid, "task_id": value} for value in ("", ".hidden", "a/b", "a%2Fb", "a\n", "a" * 257)),
            {**valid, "payload": []},
            {**valid, "created_at": "2026-11-27T14:49:35"},
            {**valid, "created_at": None},
            {**valid, "spec_version": None},
            {**valid, "spec_version": "2.0"},
            {**valid, "event_id": "custom"},
            {**valid, "priority": 0},
            {**valid, "attempt_id": "caller-attempt"},
        ]
        for instance in invalid:
            with self.subTest(instance=instance), self.assertRaises(ValidationError):
                check(instance, ref)

    def test_wire_records_preserve_extensions_and_validate_reserved_fields(self):
        task = SCHEMAS[TASK_SCHEMA]["examples"][0]
        status = SCHEMAS[STATUS_SCHEMA]["examples"][0]
        work_ref = "schemas/task-envelope.schema.json#/$defs/spooltailWorkRecord"
        status_ref = "#/components/schemas/StatusEvent"
        history_ref = "#/components/schemas/TaskHistory"
        check({**task, "future_extension": {"enabled": True}}, work_ref)
        check({**status, "status": "enriching", "future_extension": True}, status_ref)
        check({**status, "meta": {"cell": {"cell_id": "cell-y4"}}}, status_ref)
        invalid = [
            (work_ref, {**task, "event_id": "custom"}),
            (status_ref, {**status, "result": []}),
            (status_ref, {**status, "event_id": "split\nframe"}),
            (status_ref, {key: value for key, value in status.items() if key != "attempt_id"}),
            (status_ref, {**status, "meta": {"cell": {"execution_id": "exec-p2"}}}),
            (history_ref, {"task_id": "task-42", "count": 64, "events": [status] * 65}),
        ]
        for ref, instance in invalid:
            with self.subTest(ref=ref), self.assertRaises(ValidationError):
                check(instance, ref)


class SchemaTests(unittest.TestCase):
    def assert_invalid(self, ref, instances, uri=OPENAPI_URI):
        for instance in instances:
            with self.subTest(instance=instance), self.assertRaises(ValidationError):
                check(instance, ref, uri)


class InteractionTests(SchemaTests):
    def setUp(self):
        self.capabilities = sdk_examples("/relayna/capabilities")["translation"]["value"]
        self.profile = self.capabilities["interaction"]
        self.submissions = SCHEMAS[TASK_SCHEMA]["$defs"]["interactiveTaskSubmission"]["examples"]
        self.history = sdk_examples("/history/{task_id}")["translation"]["value"]
        operation = OPENAPI["paths"][INTERACTION_PATH]["post"]
        self.requests = operation["requestBody"]["content"]["application/json"]["examples"]
        self.receipts = operation["responses"]["202"]["content"]["application/json"]["examples"]

    def test_discovery_requires_paired_flag_and_self_contained_object_schemas(self):
        ref = "schemas/service-capability.schema.json"
        standard = sdk_examples("/relayna/capabilities")["standard"]["value"]
        check(standard, ref)
        check(self.capabilities, ref)
        check(standard | {"feature_flags": ["future.feature"]}, ref)
        self.assert_invalid(
            ref,
            [
                standard | {"feature_flags": ["relayna.interactions.v1"]},
                standard | {"interaction": self.profile},
                self.capabilities | {"interaction": self.profile | {"version": "2.0"}},
            ],
        )

        action = self.profile["actions"][0]
        self.assert_invalid(
            "schemas/interaction.schema.json#/$defs/capability",
            [
                without(self.profile, "actions"),
                self.profile | {"actions": [without(action, "input_schema")]},
                self.profile | {"actions": [action | {"name": "changeLanguage"}]},
            ],
        )
        for schema in (
            None,
            {},
            {"type": "string"},
            {"type": "object", "required": "text"},
            {"type": "object", "properties": {"text": {"type": "unknown"}}},
            {"type": "object", "$ref": "other.json"},
            {"type": "object", "properties": {"text": {"$ref": "https://example.org/text"}}},
            {"type": "object", "$defs": {"field": {"anyOf": [{"$dynamicRef": "//example.org/field"}]}}},
        ):
            self.assert_invalid(
                "schemas/interaction.schema.json#/$defs/capability",
                [
                    self.profile | {"input_schema": schema},
                    self.profile | {"actions": [action | {"input_schema": schema}]},
                ],
            )
        local = {
            "type": "object",
            "$defs": {"text": {"type": "string"}},
            "properties": {"language": {"$ref": "#/$defs/text"}},
        }
        check(local, "schemas/interaction.schema.json#/$defs/inputSchema")
        Draft202012Validator(local).validate({"language": "French"})

    def test_advertised_forms_validate_submission_and_custom_action_inputs(self):
        submit = self.profile["input_schema"]
        action = self.profile["actions"][0]
        request = self.requests["changeLanguage"]["value"]
        self.assertEqual(request["action"], action["name"])
        for schema in (submit, action["input_schema"]):
            Draft202012Validator.check_schema(schema)
        for submission in self.submissions:
            Draft202012Validator(submit).validate(submission["payload"])
        Draft202012Validator(action["input_schema"]).validate(request["input"])
        payload = self.submissions[0]["payload"]
        for invalid in (
            without(payload, "text"),
            payload | {"language": "unknown"},
            payload | {"formal": 1},
            payload | {"alternatives": 0.5},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValidationError):
                Draft202012Validator(submit).validate(invalid)
        with self.assertRaises(ValidationError):
            Draft202012Validator(action["input_schema"]).validate({"language": 1})

    def test_interaction_request_and_receipt_boundaries(self):
        ref = "#/components/schemas/InteractionRequest"
        answer = self.requests["answer"]["value"]
        approve = answer | {"action": "approve", "input": {"approved": False}}
        check(without(answer, "expected_revision"), ref)
        check(approve, ref)
        for action in ("pause", "resume"):
            check({"interaction_id": "a" + "_-~.0" * 51, "action": action, "input": {}}, ref)
        self.assert_invalid(
            ref,
            [
                *(without(answer, field) for field in ("interaction_id", "action", "input", "question_id")),
                without(approve, "question_id"),
                *(answer | {"interaction_id": value} for value in ("", "a\n", ".hidden", "a/b", "a" * 257)),
                *(answer | {"expected_revision": value} for value in (-1, True, 1.5, None)),
                *(answer | {"action": value} for value in ("Cancel", "cancel", "a-b", "a__b", "a_", "1a", "a\n")),
                *(
                    answer | {"input": value}
                    for value in ([], {}, {"answer": ""}, {"answer": 1}, {"answer": "a", "b": 1})
                ),
                approve | {"input": {"approved": "false"}},
                approve | {"input": {"approved": 1}},
                answer | {"action": "pause"},
                answer | {"action": "resume"},
                answer | {"question_id": "q/1"},
                answer | {"task_id": "different"},
            ],
        )
        receipt = self.receipts["answer"]["value"]
        self.assert_invalid(
            "#/components/schemas/InteractionReceipt",
            [
                *(without(receipt, field) for field in receipt),
                receipt | {"status": "applied"},
                receipt | {"offset": "8"},
                receipt | {"interaction_id": "a/b"},
                receipt | {"input": {}},
            ],
        )

    def test_receipt_offset_is_nonnegative_on_every_interaction_route(self):
        receipt = self.receipts["answer"]["value"]
        for document, uri, path in (
            (OPENAPI, OPENAPI_URI, INTERACTION_PATH),
            (GATEWAY_OPENAPI, GATEWAY_URI, "/services/{service}" + INTERACTION_PATH),
            (GATEWAY_OPENAPI, GATEWAY_URI, "/v1/tasks/{service}~{id}/interactions"),
        ):
            with self.subTest(path=path):
                response = document["paths"][path]["post"]["responses"]["202"]
                if "$ref" in response:
                    response = REGISTRY.resolver(uri).lookup(response["$ref"]).contents
                ref = response["content"]["application/json"]["schema"]["$ref"]
                check(receipt | {"offset": 0}, ref, uri)
                with self.assertRaises(ValidationError):
                    check(receipt | {"offset": -1}, ref, uri)

    def test_gateway_preserves_registration_grants_and_interaction_shapes(self):
        paths = GATEWAY_OPENAPI["paths"]
        resolve = REGISTRY.resolver(GATEWAY_URI).lookup
        discovery = paths["/services/{service}/relayna/capabilities"]["get"]
        response = resolve(discovery["responses"]["200"]["$ref"]).contents
        self.assertEqual(response, OPENAPI["paths"]["/relayna/capabilities"]["get"]["responses"]["200"])
        self.assertEqual(GATEWAY_OPENAPI["security"], [{"RelaynaKey": []}])
        for path in ("/services/{service}" + INTERACTION_PATH, "/v1/tasks/{service}~{id}/interactions"):
            with self.subTest(path=path):
                operation = paths[path]["post"]
                self.assertNotIn("security", operation)
                self.assertTrue({"202", "401", "403", "404", "409", "422"} <= operation["responses"].keys())
                for component, fixture in (
                    (operation["requestBody"], self.requests["answer"]),
                    (operation["responses"]["202"], self.receipts["answer"]),
                ):
                    media = resolve(component["$ref"]).contents["content"]["application/json"]
                    expected = fixture["value"]
                    if path.startswith("/v1/tasks/") and "task_id" in expected:
                        expected = expected | {"task_id": "translate~" + expected["task_id"]}
                    self.assertEqual(media["example"], expected)
                    check(media["example"], media["schema"]["$ref"], GATEWAY_URI)

    def test_translation_receipts_feedback_and_terminal_status(self):
        task_id = self.submissions[0]["task_id"]
        self.assertEqual(self.history["task_id"], task_id)
        events = self.history["events"]
        self.assertEqual(len({event["event_id"] for event in events}), len(events))
        self.assertEqual(
            [event["status"] for event in events],
            ["waiting_for_input", "feedback", "feedback", "finalizing", "completed"],
        )
        for event in events:
            check(event, "#/components/schemas/InteractiveStatusEvent")
            check({"task_id": task_id, "event": event}, "#/components/schemas/TaskStatus")

        waiting, rejected, applied, finalizing, completed = [event["meta"]["interaction"] for event in events]
        for name, feedback in (("staleAnswer", rejected), ("answer", applied)):
            request = self.requests[name]["value"]
            receipt = self.receipts[name]["value"]
            self.assertEqual(receipt["task_id"], task_id)
            self.assertEqual(receipt["interaction_id"], request["interaction_id"])
            self.assertEqual(feedback["interaction_id"], request["interaction_id"])
            self.assertEqual(feedback["action"], request["action"])
            self.assertEqual(request["expected_revision"], waiting["revision"])
            self.assertIn(request["action"], waiting["allowed_actions"])
            self.assertNotIn("input", feedback)
        self.assertNotEqual(self.requests["staleAnswer"]["value"]["question_id"], waiting["question"]["id"])
        self.assertEqual(self.requests["answer"]["value"]["question_id"], waiting["question"]["id"])
        self.assertEqual((rejected["disposition"], rejected["revision"]), ("rejected", waiting["revision"]))
        self.assertEqual((applied["disposition"], applied["revision"]), ("applied", waiting["revision"] + 1))
        self.assertEqual(finalizing["allowed_actions"], [])
        self.assertEqual(finalizing["revision"], applied["revision"])
        self.assertEqual(completed["revision"], applied["revision"])

    def test_only_interactive_events_require_interaction_metadata(self):
        ref = "#/components/schemas/InteractiveStatusEvent"
        waiting, feedback = self.history["events"][:2]
        state = feedback["meta"]["interaction"]
        question = waiting["meta"]["interaction"]["question"]
        for status in ("running", "waiting_for_approval", "paused", "revising", "failed", "cancelled"):
            check(waiting | {"status": status, "meta": {"interaction": {"revision": 0}}}, ref)
        legacy = waiting | {"status": "processing", "meta": {"custom": True}}
        check(legacy, "#/components/schemas/StatusEvent")
        self.assert_invalid(
            ref,
            [
                legacy,
                feedback | {"meta": {}},
                waiting | {"status": "unknown"},
                feedback | {"meta": {"interaction": state, "input": {"answer": "private"}}},
            ],
        )
        self.assert_invalid(
            "#/components/schemas/StatusEvent",
            [
                feedback | {"meta": {"interaction": invalid}}
                for invalid in [
                    *(without(state, key) for key in ("revision", "interaction_id", "action", "disposition")),
                    state | {"revision": -1},
                    state | {"disposition": "received"},
                    state | {"allowed_actions": ["Invalid"]},
                    state | {"input": {"answer": "private"}},
                    state | {"question": question | {"expires_at": "2026-11-27T15:05:00"}},
                    state | {"question": question | {"choices": [1]}},
                    state | {"question": question | {"answer": "private"}},
                    state | {"question": {"prompt": "Missing ID"}},
                ]
            ],
        )

    def test_child_lineage_is_opt_in_and_uses_a_distinct_task(self):
        parent, child = self.submissions
        ref = "#/components/schemas/InteractiveTaskSubmission"
        check(parent, ref)
        check(child, ref)
        self.assertNotEqual(child["task_id"], parent["task_id"])
        lineage = {k: v for k, v in child["payload"].items() if k.startswith("parent_")}
        self.assertEqual(lineage["parent_task_id"], parent["task_id"])
        self.assertEqual(lineage["parent_revision"], self.history["events"][-1]["meta"]["interaction"]["revision"])
        status = self.history["events"][0] | {"task_id": child["task_id"], "status": "running"}
        check(
            status | {"meta": {"interaction": lineage | {"revision": 0}}}, "#/components/schemas/InteractiveStatusEvent"
        )
        self.assert_invalid(ref, [child | lineage])
        for invalid in ({"parent_revision": -1}, {"parent_service": ""}, {"parent_task_id": "bad/id"}):
            submission = child | {"payload": child["payload"] | invalid}
            check(submission, "#/components/schemas/TaskSubmission")
            self.assert_invalid(ref, [submission])
            self.assert_invalid(
                "#/components/schemas/StatusEvent", [status | {"meta": {"interaction": invalid | {"revision": 0}}}]
            )


class ConversationTests(SchemaTests):
    def setUp(self):
        self.discovery = sdk_examples("/relayna/capabilities")["translate"]["value"]
        self.history = sdk_examples("/history/{task_id}")["conversation"]["value"]["events"]
        body = OPENAPI["paths"][INTERACTION_PATH]["post"]["requestBody"]["content"]["application/json"]
        self.commands = {name: example["value"] for name, example in body["examples"].items()}

    def test_opt_in_requires_both_profiles_and_consistent_actions(self):
        ref = "schemas/service-capability.schema.json"
        service = self.discovery
        descriptor = service["conversation"]
        actions = service["interaction"]
        catalog = PREVIEW["paths"]["/api/services"]["get"]["responses"]["200"]["content"]["application/json"]
        search = catalog["example"]["services"][0]
        check(service | without(search, "id"), ref)
        check(service | {"conversation": descriptor | {"side_effects": "external"}}, ref)
        for strategy in ("live", "reexecute", "incremental", "postprocess", "clarify", "read_only"):
            check(service | {"conversation": descriptor | {"strategy": strategy}}, ref)
        self.assert_invalid(
            ref,
            [
                without(service, "conversation"),
                without(service, "interaction"),
                service | {"feature_flags": ["relayna.interactions.v1"]},
                service | {"feature_flags": ["relayna.conversation.v1"]},
                service | {"interaction": actions | {"actions": []}},
                *(service | {"conversation": without(descriptor, field)} for field in descriptor),
                *(
                    service | {"conversation": descriptor | {field: invalid}}
                    for field, invalid in (
                        ("version", "2.0"),
                        ("natural_language", False),
                        ("strategy", "custom"),
                        ("streaming", 1),
                        ("revisions", False),
                        ("side_effects", "auto"),
                        ("output", "html"),
                    )
                ),
            ],
        )

    def test_commands_are_scoped_to_the_opt_in_service(self):
        ref = "#/components/schemas/ConversationInteraction"
        forms = {action["name"]: action["input_schema"] for action in self.discovery["interaction"]["actions"]}
        for name in ("question", "edit", "restore", "finish"):
            request = self.commands[name]
            check(request, ref)
            Draft202012Validator(forms[request["action"]]).validate(request["input"])
            self.assert_invalid(ref, [without(request, "expected_revision")])
            for path in ("/services/{service}" + INTERACTION_PATH, "/v1/tasks/{service}~{id}/interactions"):
                operation = GATEWAY_OPENAPI["paths"][path]["post"]
                body = REGISTRY.resolver(GATEWAY_URI).lookup(operation["requestBody"]["$ref"]).contents
                check(request, body["content"]["application/json"]["schema"]["$ref"], GATEWAY_URI)
        message = self.commands["question"]
        restore = self.commands["restore"]
        self.assert_invalid(
            ref,
            [
                *(message | {"input": data} for data in ({}, {"text": " "}, {"text": 5}, {"text": "x", "extra": 1})),
                *(restore | {"input": {"content_revision": value}} for value in (0, -1, 2.5, True, "1")),
                self.commands["finish"] | {"input": {"text": "replacement"}},
                restore | {"input": {"revision": 1}},
                restore | {"input": {"content_revision": 1, "text": "replacement"}},
            ],
        )
        # A pre-existing custom action with the same name retains the generic v1 request shape.
        check(
            without(message, "expected_revision") | {"input": {"body": "x"}}, "#/components/schemas/InteractionRequest"
        )

    def test_public_metadata_and_output_boundaries(self):
        ref = "#/components/schemas/StatusEvent"
        snapshot, _, _, partial = self.history[:4]
        for metadata in ({"description": "x" * 256}, {"sequence": 0}, {"partial": False}):
            check(snapshot | {"meta": {"conversation": metadata}}, ref)
        self.assert_invalid(
            ref,
            [
                *(
                    snapshot | {"meta": {"conversation": value}}
                    for value in (
                        {},
                        None,
                        {"reply_to": "x/y"},
                        {"text": "private"},
                        {"unknown": "x"},
                        {"description": "x" * 257},
                        {"content_revision": 0},
                        {"content_revision": True},
                        {"parent_content_revision": 1},
                        {"content_revision": 2, "parent_content_revision": 0},
                        {"partial": 1},
                        {"sequence": -1},
                        {"sequence": 1.5},
                    )
                ),
                *(
                    partial | {"meta": partial["meta"] | {"conversation": value}}
                    for value in ({"partial": True}, {"partial": True, "sequence": 1, "content_revision": 1})
                ),
                *(
                    partial | {"meta": partial["meta"] | {"interaction": {"revision": 1, "allowed_actions": [action]}}}
                    for action in ("restore", "finish")
                ),
                partial | {"status": "completed"},
                partial | {"meta": without(partial["meta"], "interaction")},
                *(without(event, "result") for event in (partial, snapshot)),
                *(event | {"result": {"text": []}} for event in (partial, snapshot)),
                *(
                    event | {"status": status}
                    for event in (partial, snapshot)
                    for status in ("failed", "cancelled", "waiting_for_approval")
                ),
            ],
        )

    def test_replay_distinguishes_commands_partials_and_immutable_content(self):
        submission = {"task_id": "translate-3", "payload": {"text": "Hello everyone.", "language": "French"}}
        check(submission, "#/components/schemas/InteractiveTaskSubmission")
        Draft202012Validator(self.discovery["interaction"]["input_schema"]).validate(submission["payload"])
        events = self.history
        self.assertEqual(len({event["event_id"] for event in events}), len(events))
        for event in events:
            check(event, "#/components/schemas/InteractiveStatusEvent")
            check({"task_id": submission["task_id"], "event": event}, "#/components/schemas/TaskStatus")
            self.assertEqual(event["task_id"], submission["task_id"])
        first, reply, edit, start, end, second, restore, branch, finish, terminal = events
        for name, previous, feedback in (
            ("question", first, reply),
            ("edit", reply, edit),
            ("restore", second, restore),
            ("finish", branch, finish),
        ):
            request = self.commands[name]
            state = feedback["meta"]["interaction"]
            self.assertEqual(request["expected_revision"], previous["meta"]["interaction"]["revision"])
            self.assertEqual(request["action"], state["action"])
            self.assertEqual(request["interaction_id"], state["interaction_id"])
            self.assertEqual(state["disposition"], "applied")
            self.assertEqual(state["revision"], request["expected_revision"] + (name != "question"))
        self.assertEqual(reply["meta"]["conversation"], {"reply_to": self.commands["question"]["interaction_id"]})
        self.assertTrue(reply["message"])
        for part in (start, end):
            self.assertTrue(part["meta"]["conversation"]["partial"])
            self.assertEqual(part["meta"]["interaction"]["revision"], edit["meta"]["interaction"]["revision"])
            self.assertTrue({"finish", "restore"}.isdisjoint(part["meta"]["interaction"]["allowed_actions"]))
        self.assertLess(start["meta"]["conversation"]["sequence"], end["meta"]["conversation"]["sequence"])
        self.assertTrue(end["result"]["text"].startswith(start["result"]["text"]))
        snapshots = [event["meta"]["conversation"] for event in (first, second, branch, terminal)]
        self.assertEqual([item["content_revision"] for item in snapshots], [1, 2, 3, 3])
        self.assertEqual(snapshots[2]["parent_content_revision"], self.commands["restore"]["input"]["content_revision"])
        self.assertEqual(first["result"], branch["result"])
        self.assertNotEqual(second["result"], branch["result"])
        self.assertEqual(terminal["result"], branch["result"])
        self.assertEqual(terminal["status"], "completed")

    def test_usage_requires_a_public_snapshot_and_known_measurements(self):
        ref = "#/components/schemas/StatusEvent"
        first, reply, _, partial, _, draft = self.history[:6]
        usage = draft["meta"]["revision_usage"]
        self.assertNotIn("revision_usage", first["meta"])
        for status in ("running", "revising", "completed"):
            check(draft | {"status": status}, ref)
        self.assert_invalid(
            ref,
            [
                *(event | {"meta": event["meta"] | {"revision_usage": usage}} for event in (reply, partial)),
                draft | {"meta": without(draft["meta"], "conversation")},
                draft | {"meta": {"conversation": {"content_revision": 2, "revision_usage": usage}}},
                without(draft, "result"),
                *(
                    draft | {"status": status}
                    for status in (
                        "paused",
                        "feedback",
                        "waiting_for_input",
                        "waiting_for_approval",
                        "finalizing",
                        "cancelled",
                        "failed",
                    )
                ),
                *(
                    draft | {"meta": draft["meta"] | {"revision_usage": value}}
                    for value in (
                        None,
                        {},
                        without(usage, "latency_ms"),
                        usage | {"prompt": "private"},
                        usage | {"model": 4},
                    )
                ),
            ],
        )
        measurement = "#/components/schemas/RevisionUsage"
        check({"latency_ms": 0}, measurement)
        for field in ("latency_ms", "input_tokens", "output_tokens", "reused_segments", "estimated_cost_usd"):
            invalid = [-1, True, None, "2"]
            if field != "estimated_cost_usd":
                invalid.append(0.5)
            self.assert_invalid(measurement, [usage | {field: value} for value in invalid])
        for value in (float("nan"), float("inf"), -float("inf")):
            with self.assertRaises(ValueError):
                check(usage | {"estimated_cost_usd": value}, measurement)

    def test_gateway_revision_usage_matches_distinct_measured_snapshots(self):
        rows = {}
        for event in self.history:
            meta = event["meta"]
            if "revision_usage" in meta:
                revision = meta["conversation"]["content_revision"]
                row = {"content_revision": revision, **meta["revision_usage"]}
                self.assertEqual(rows.setdefault(revision, row), row)
        self.assertEqual(list(rows), [2, 3])
        self.assertEqual(self.history[-3]["meta"]["revision_usage"], self.history[-1]["meta"]["revision_usage"])
        for prefix in ("/services/{service}/tasks/{task_id}", "/v1/tasks/{task_id}"):
            operation = GATEWAY_OPENAPI["paths"][prefix + "/revisions/usage"]["get"]
            self.assertNotIn("security", operation)
            self.assertNotIn("requestBody", operation)
            responses = operation["responses"]
            self.assertTrue({"401", "403", "404", "413", "429", "502", "504"} <= responses.keys())
            response = REGISTRY.resolver(GATEWAY_URI).lookup(responses["200"]["$ref"]).contents
            media = response["content"]["application/json"]
            ref, example = media["schema"]["$ref"], media["example"]
            check(example, ref, GATEWAY_URI)
            self.assertEqual(example["revisions"], list(rows.values()))
            check(example | {"revisions": []}, ref, GATEWAY_URI)
            check(example | {"history_truncated": True, "revisions": [rows[3]]}, ref, GATEWAY_URI)
            self.assert_invalid(
                ref,
                [
                    without(example, "history_truncated"),
                    example | {"revisions": [rows[2], rows[2]]},
                    *(
                        example | {"revisions": [row]}
                        for row in (
                            without(rows[2], "content_revision"),
                            rows[2] | {"content_revision": 0},
                            without(rows[2], "latency_ms"),
                            rows[2] | {"text": "private"},
                            rows[2] | {"model": "invalid model"},
                            rows[2] | {"model": "x" * 129},
                        )
                    ),
                ],
                GATEWAY_URI,
            )

    def test_source_results_support_text_only_and_structured_readers(self):
        result = sdk_examples("/history/{task_id}")["sources"]["value"]["events"][0]["result"]
        ref = "#/components/schemas/SourceResult"
        check(result, ref)
        check(without(result, "sources"), ref)
        # contentSchema is an annotation. Check the decoded text independently.
        decoded = json.loads(result["text"])
        check(decoded, "schemas/conversation.schema.json#/$defs/sources")
        self.assertEqual(decoded, result["sources"])
        self.assert_invalid(
            ref,
            [
                without(result, "text"),
                result | {"text": decoded},
                result | {"sources": [without(decoded[0], "url")]},
                result | {"sources": [decoded[0] | {"snippet": False}]},
            ],
        )


def check_workflow(nodes, catalog):
    """Check graph and registration constraints beyond the request schema."""
    check({"nodes": nodes}, "#/components/schemas/WorkflowRequest", PREVIEW_URI)
    edges = {node["id"]: node.get("depends_on", []) for node in nodes}
    if len(edges) != len(nodes) or any(parent not in edges for parents in edges.values() for parent in parents):
        raise ValueError("Duplicate node or unknown dependency")
    TopologicalSorter(edges).prepare()
    for node in nodes:
        service = catalog.get(node["service"], {})
        descriptor = service.get("conversation") or service.get("service_profile", {})
        if descriptor.get("side_effects") != "read_only" or descriptor.get("strategy") == "clarify":
            raise ValueError("Ineligible registration")
        schema = service["interaction"]["input_schema"]
        payload = node["payload"]
        if edges[node["id"]]:
            if schema["properties"].get("text", {}).get("type") != "string":
                raise ValueError("Cannot accept parent text")
            payload = payload | {"text": "Solar results\n\nWind results"}
        Draft202012Validator(schema).validate(payload)


class CoordinatorPreviewTests(SchemaTests):
    def setUp(self):
        paths = PREVIEW["paths"]
        self.catalog = paths["/api/services"]["get"]["responses"]["200"]["content"]["application/json"]["example"]
        request = paths["/api/conversations/{id}/messages"]["post"]["requestBody"]
        self.turns = {
            name: example["value"] for name, example in request["content"]["application/json"]["examples"].items()
        }

    def test_preview_is_session_scoped_and_reuses_the_sdk_stream(self):
        self.assertEqual(PREVIEW["security"], [{"DemoSession": []}])
        self.assertEqual(
            PREVIEW["components"]["securitySchemes"]["DemoSession"],
            {"type": "apiKey", "in": "header", "name": "X-Demo-Session"},
        )
        for document in (OPENAPI, GATEWAY_OPENAPI):
            self.assertFalse(any(path.startswith("/api/") for path in document["paths"]))
        for methods in PREVIEW["paths"].values():
            for method in ("get", "post"):
                if method in methods:
                    self.assertNotIn("security", methods[method])
        stream = PREVIEW["paths"]["/api/tasks/{id}/events"]["get"]
        self.assertEqual(stream["parameters"][0]["name"], "Last-Event-ID")
        response = REGISTRY.resolver(PREVIEW_URI).lookup(stream["responses"]["200"]["$ref"]).contents
        self.assertEqual(response, OPENAPI["paths"]["/events/{task_id}"]["get"]["responses"]["200"])

    def test_exclusive_turn_shapes_and_parent_selection(self):
        text, decision, task = [self.turns[name] for name in ("text", "decision", "structured")]
        turn = "#/components/schemas/Turn"
        start = "#/components/schemas/TaskStart"
        check(decision | {"decision": "stop"}, turn, PREVIEW_URI)
        check({"turn_id": task["turn_id"], "prompt": "Translate this."}, start, PREVIEW_URI)
        for ref in (turn, start):
            check(without(without(task, "content_revision"), "parent_task_id"), ref, PREVIEW_URI)
            self.assert_invalid(
                ref,
                [
                    without(task, "parent_task_id"),
                    without(task, "payload"),
                    without(task, "service"),
                    task | {"content_revision": 0},
                    task | {"content_revision": True},
                    task | {"parent_revision": 2},
                    task | {"payload": {"parent_service": "other"}},
                    task | {"text": "extra"},
                    task | {"prompt": "extra"},
                    task | {"turn_id": "bad"},
                ],
                PREVIEW_URI,
            )
        self.assert_invalid(
            turn,
            [
                without(text, "turn_id"),
                without(text, "text"),
                text | {"text": " "},
                text | {"decision": "stop"},
                decision | {"decision": "approve"},
                decision | {"decision": "finish"},
                {"turn_id": task["turn_id"], "prompt": "Translate this."},
            ],
            PREVIEW_URI,
        )
        self.assert_invalid(
            "#/components/schemas/TaskSubmission",
            [
                {"task_id": "child", "payload": {}, "content_revision": 1},
            ],
        )

    def test_workflow_turns_and_graph_boundaries(self):
        turn = "#/components/schemas/Turn"
        workflow, rerun = self.turns["workflow"], self.turns["rerun"]
        for name in ("workflow", "rerun", "cancel", "resume"):
            request = self.turns[name]
            self.assert_invalid(turn, [without(request, "turn_id"), request | {"text": "also"}], PREVIEW_URI)
        self.assert_invalid(
            turn,
            [
                workflow | rerun,
                workflow | self.turns["structured"],
                rerun | self.turns["cancel"],
                *(
                    rerun | {"rerun": value}
                    for value in (
                        {"node_id": "solar"},
                        {"payload": {}},
                        {"node_id": "2", "payload": {}},
                        rerun["rerun"] | {"service": "search"},
                        rerun["rerun"] | {"payload": {"parent_task_id": "other"}},
                    )
                ),
            ],
            PREVIEW_URI,
        )
        self.assertTrue(self.catalog["workflows_enabled"])
        check(without(self.catalog, "workflows_enabled"), "#/components/schemas/Catalog", PREVIEW_URI)
        catalog = {item["id"]: item for item in self.catalog["services"]}
        nodes = workflow["workflow"]["nodes"]
        solar, wind, summary = nodes
        check_workflow(nodes, catalog)
        check_workflow([summary, wind, solar], catalog)
        roots = [solar | {"id": f"n{i}"} for i in range(13)]
        check_workflow(roots[:12], catalog)
        self.assert_invalid(
            "#/components/schemas/WorkflowRequest",
            [
                {"nodes": items}
                for items in (
                    [],
                    roots,
                    [solar, solar],
                    [without(solar, "payload")],
                    [solar | {"status": "running"}],
                    [solar | {"payload": []}],
                    [solar | {"payload": {"parent_revision": 1}}],
                    [solar, summary | {"depends_on": ["solar", "solar"]}],
                    [solar, wind, summary | {"payload": {"text": "override"}}],
                    *([solar | {"id": value}] for value in ("", "1x", "x/y", "x\n", "x" * 49)),
                )
            ],
            PREVIEW_URI,
        )
        for invalid in (
            [solar, wind | {"id": "solar"}],
            [solar, summary],
            [summary | {"depends_on": ["summary"]}],
            [solar | {"depends_on": ["summary"]}, wind, summary],
            [solar | {"service": "unknown"}],
            [solar, wind | {"depends_on": ["solar"]}],
        ):
            with self.subTest(nodes=invalid), self.assertRaises(ValueError):
                check_workflow(invalid, catalog)
        with self.assertRaises(ValidationError):
            check_workflow([solar, wind, summary | {"payload": {"bullets": 0}}], catalog)
        search = catalog["search"]
        for override in ({"side_effects": "external"}, {"strategy": "clarify"}):
            with self.assertRaises(ValueError):
                check_workflow(
                    nodes, catalog | {"search": search | {"conversation": search["conversation"] | override}}
                )

    def test_conversation_sse_replaces_detail_and_preserves_unaffected_work(self):
        stream = PREVIEW["paths"]["/api/conversations/{id}/events"]["get"]
        self.assertNotIn("parameters", stream)
        media = stream["responses"]["200"]["content"]["text/event-stream"]
        ref = media["x-relayna-sse-events"]["message"]["dataSchema"]["$ref"]
        self.assertEqual(ref, "#/components/schemas/Conversation")
        self.assertTrue(media["example"].endswith("\n\n"))
        details = []
        for frame in media["example"].strip().split("\n\n"):
            self.assertTrue(frame.startswith("data: "))
            detail = json.loads(frame.removeprefix("data: "))
            check(detail, ref, PREVIEW_URI)
            details.append(detail)
        before, after = details
        self.assertEqual(before["conversation_id"], after["conversation_id"])
        self.assertEqual(before["messages"], after["messages"][: len(before["messages"])])
        solar, wind, summary = before["workflow"]["nodes"]
        for request, node in zip(self.turns["workflow"]["workflow"]["nodes"], (solar, wind, summary), strict=True):
            self.assertEqual(
                {"depends_on": [], **request}, {key: node[key] for key in ("id", "service", "payload", "depends_on")}
            )
            self.assertEqual(node["generation"], 1)
        replacement, unchanged, pending = after["workflow"]["nodes"]
        rerun = self.turns["rerun"]["rerun"]
        self.assertEqual(solar["id"], rerun["node_id"])
        self.assertEqual(replacement["payload"], rerun["payload"])
        self.assertNotEqual(replacement["task_id"], solar["task_id"])
        self.assertEqual(replacement["generation"], solar["generation"] + 1)
        self.assertEqual(unchanged, wind)
        self.assertEqual(
            pending, without(summary, "task_id") | {"generation": summary["generation"] + 1, "status": "pending"}
        )
        self.assertIn(summary["task_id"], [message.get("task_id") for message in after["messages"]])
        check(before | {"expired": True}, ref, PREVIEW_URI)
        self.assert_invalid(
            ref,
            [
                before | {"expired": 1},
                before | {"workflow": {"status": "pending", "nodes": [solar]}},
                *(
                    before | {"workflow": {"status": "running", "nodes": [invalid]}}
                    for invalid in (
                        without(solar, "generation"),
                        solar | {"generation": 0},
                        solar | {"task_id": None},
                        without(solar, "task_id"),
                        solar | {"status": "pending"},
                        solar | {"status": "done"},
                        without(solar, "depends_on"),
                    )
                ),
            ],
            PREVIEW_URI,
        )

    def test_conversation_creation_and_linked_timeline(self):
        paths = PREVIEW["paths"]
        detail = paths["/api/conversations/{id}"]["get"]["responses"]["200"]["content"]["application/json"]["example"]
        create = "#/components/schemas/CreateConversation"
        check({"conversation_id": detail["conversation_id"]}, create, PREVIEW_URI)
        self.assert_invalid(create, [{}, {"conversation_id": "bad"}, detail], PREVIEW_URI)
        linked = detail["messages"][1]
        self.assertEqual((linked["role"], linked["service"], linked["task_id"]), ("assistant", "search", "search-1"))
        self.assertTrue(detail["review_required"])
        self.assertFalse(detail["busy"])
        self.assert_invalid(
            "#/components/schemas/Conversation",
            [
                *(without(detail, key) for key in detail),
                detail | {"messages": [without(linked, "service")]},
                detail | {"messages": [linked | {"role": "system"}]},
                detail | {"messages": [linked | {"role": "user"}]},
                detail | {"busy": 1},
            ],
            PREVIEW_URI,
        )


def check_portable_forms(entry):
    """Compare values and validate embedded schemas beyond JSON Schema's structural checks."""
    profile = entry["service_profile"]
    interaction = entry.get("interaction")
    actions = []
    if interaction:
        if any(interaction[key] != profile[key] for key in ("title", "input_schema")):
            raise ValueError("Inconsistent portable form")
        actions = interaction["actions"]
        if len({action["name"] for action in actions}) != len(actions):
            raise ValueError("Duplicate action")
    for form in [profile["input_schema"], *(action["input_schema"] for action in actions)]:
        Draft202012Validator.check_schema(form)
        fields = form.get("properties", {})
        if set(form.get("required", [])) - fields.keys():
            raise ValueError("Unknown required field")
        for field in fields.values():
            for low, high in (("minimum", "maximum"), ("minLength", "maxLength")):
                if low in field and high in field and field[low] > field[high]:
                    raise ValueError("Inverted bounds")
            validator = Draft202012Validator(field)
            for value in field.get("enum", []):
                validator.validate(value)
            if "default" in field:
                validator.validate(field["default"])


class PortableServiceTests(SchemaTests):
    discovery = "schemas/service-capability.schema.json"
    catalog_ref = "#/components/schemas/Catalog"

    def setUp(self):
        self.examples = sdk_examples("/relayna/capabilities")
        catalog = PREVIEW["paths"]["/api/services"]["get"]["responses"]["200"]["content"]["application/json"]["example"]
        self.catalog = {service["id"]: service for service in catalog["services"]}

    def test_backend_mode_matrix_from_discovery_to_terminal_result(self):
        cases = [
            ("report", "standard", "report", {"text": "Solar energy"}),
            ("review", "interactive", "review", {"text": "Solar energy"}),
            ("translate", "conversational", "conversation", {"text": "Hello everyone.", "language": "French"}),
        ]
        for backend in ("spooltail", "rabbitmq_redis"):
            for service, mode, trace, payload in cases:
                with self.subTest(backend=backend, mode=mode):
                    caps = self.examples[f"{service}_{backend}"]["value"]
                    check(caps, self.discovery)
                    check_portable_forms(caps)
                    profile = caps["service_profile"]
                    self.assertEqual((profile["backend"], profile["mode"]), (backend, mode))
                    self.assertEqual("interaction" in caps, mode != "standard")
                    self.assertEqual("conversation" in caps, mode == "conversational")
                    self.assertEqual("spooltail.broker.v1" in caps["feature_flags"], backend == "spooltail")
                    form = profile["input_schema"]
                    Draft202012Validator(form).validate(payload)
                    with self.assertRaises(ValidationError):
                        Draft202012Validator(form).validate(payload | {"text": []})
                    history = sdk_examples("/history/{task_id}")[trace]["value"]
                    task_id, events = history["task_id"], history["events"]
                    check({"task_id": task_id, "payload": payload}, "#/components/schemas/TaskSubmission")
                    check({"task_id": task_id}, "#/components/schemas/TaskAccepted")
                    self.assertEqual(len({event["event_id"] for event in events}), len(events))
                    terminals = [e for e in events if e["status"] in {"completed", "failed", "cancelled"}]
                    self.assertEqual(terminals, [events[-1]])
                    check({"task_id": task_id, "event": events[-1]}, "#/components/schemas/TaskStatus")
                    self.assertIsInstance(events[-1]["result"]["text"], str)
                    if mode == "standard":
                        self.assertFalse(any("interaction" in event.get("meta", {}) for event in events))
                    else:
                        for event in events:
                            check(event, "#/components/schemas/InteractiveStatusEvent")

                    entry = {"id": service, "service_profile": profile}
                    entry["interaction"] = caps.get("interaction") or {
                        **{key: profile[key] for key in ("version", "title", "description", "input_schema")},
                        "actions": [],
                    }
                    if "conversation" in caps:
                        entry["conversation"] = caps["conversation"]
                    check({"services": [entry], "planner_enabled": False}, self.catalog_ref, PREVIEW_URI)
                    check_portable_forms(entry)
                    if service in self.catalog and backend == "spooltail":
                        self.assertEqual(entry, self.catalog[service])

    def test_portable_pairing_flags_and_cancellation(self):
        for backend in ("spooltail", "rabbitmq_redis"):
            caps = self.examples[f"report_{backend}"]["value"]
            profile, flags = caps["service_profile"], caps["feature_flags"]
            disabled = caps | {
                "service_profile": profile | {"cancellation": False},
                "feature_flags": [flag for flag in flags if not flag.endswith(".cancel.v1")],
            }
            check(disabled, self.discovery)
            check(caps | {"feature_flags": [*flags, "future.feature"]}, self.discovery)
            self.assert_invalid(
                self.discovery,
                [
                    without(caps, "service_profile"),
                    caps | {"topology_kind": "rabbitmq_redis" if backend == "spooltail" else "spooltail"},
                    caps
                    | {
                        "interaction": self.catalog["report"]["interaction"],
                        "feature_flags": [*flags, "relayna.interactions.v1"],
                    },
                    disabled | {"feature_flags": flags},
                    *(
                        caps | {"feature_flags": [f for f in flags if f != flag]}
                        for flag in ("relayna.service.v1", "relayna.task_history.v1", "relayna.cancel.v1")
                    ),
                ],
            )
        caps = self.examples["report_rabbitmq_redis"]["value"]
        profile, flags = caps["service_profile"], caps["feature_flags"]
        self.assert_invalid(
            self.discovery,
            [
                caps | {"feature_flags": [*flags, flag]}
                for flag in ("spooltail.broker.v1", "spooltail.task_history.v1", "spooltail.cancel.v1")
            ],
        )
        self.assert_invalid(
            "#/components/schemas/ServiceProfile",
            [
                *(without(profile, field) for field in profile),
                *(
                    profile | change
                    for change in (
                        {"version": "2.0"},
                        {"mode": "chat"},
                        {"backend": "redis"},
                        {"url": "private"},
                        {"cancellation": 1},
                        {"output": "html"},
                        {"side_effects": "unknown"},
                    )
                ),
            ],
        )

    def test_portable_descriptors_and_forms_fail_closed(self):
        review = self.examples["review_spooltail"]["value"]
        interaction = review["interaction"]
        action = interaction["actions"][0]
        chat = self.examples["translate_rabbitmq_redis"]["value"]
        self.assert_invalid(
            self.discovery,
            [
                review | {"service_profile": review["service_profile"] | {"mode": "conversational"}},
                chat | {"service_profile": chat["service_profile"] | {"mode": "interactive"}},
                *(
                    chat | {"conversation": chat["conversation"] | change}
                    for change in ({"side_effects": "external"}, {"output": "sources"})
                ),
                *(
                    review | {"interaction": interaction | {"actions": actions}}
                    for actions in (
                        [],
                        [action | {"name": "cancel"}],
                        [action | {"name": "message"}],
                        [action | {"name": "restore"}],
                    )
                ),
            ],
        )
        for change in ({"title": "Other"}, {"input_schema": {"type": "object"}}, {"actions": [action, action]}):
            with self.assertRaises(ValueError):
                check_portable_forms(review | {"interaction": interaction | change})
        for field in (
            {"type": "object"},
            {"type": "array"},
            {"type": "number"},
            {"type": "string", "pattern": ".*"},
            {"$ref": "#/x"},
            {"type": "boolean", "default": 1},
            {"type": "integer", "enum": [True]},
        ):
            form = {"type": "object", "properties": {"text": field}}
            self.assert_invalid(
                self.discovery,
                [
                    review | {"service_profile": review["service_profile"] | {"input_schema": form}},
                    review | {"interaction": interaction | {"actions": [action | {"input_schema": form}]}},
                ],
            )
        form = interaction["input_schema"]
        self.assert_invalid(
            "schemas/service-profile.schema.json#/$defs/form",
            [form | {"additionalProperties": True}, form | {"$ref": "https://example.org"}],
        )
        self.assert_invalid(
            "#/components/schemas/ServiceProfile",
            [
                review["service_profile"] | {"input_schema": form | {"properties": {name: {"type": "string"}}}}
                for name in ("parent_task_id", "parent_service", "parent_revision", "$syntax")
            ],
        )
        for change in (
            {"required": ["absent"]},
            {"properties": {"text": {"type": "string", "minLength": 4, "maxLength": 3}}},
        ):
            with self.assertRaises(ValueError):
                check_portable_forms({"service_profile": {"input_schema": form | change}})

    def test_gateway_aliases_and_errors(self):
        paths = GATEWAY_OPENAPI["paths"]
        resolve = REGISTRY.resolver(GATEWAY_URI).lookup
        for method, route, alias, success in (
            ("post", "/tasks", "", "202"),
            ("get", "/status/{task_id}", "/{task_id}", "200"),
            ("get", "/history/{task_id}", "/{task_id}/history", "200"),
            ("get", "/events/{task_id}", "/{task_id}/events", "200"),
            ("post", "/tasks/{task_id}/cancel", "/{task_id}/cancel", "202"),
        ):
            registered = paths["/services/{service}" + route][method]
            global_route = paths["/v1/tasks" + alias][method]
            self.assertEqual(registered["responses"][success], global_route["responses"][success])
            for op in (registered, global_route):
                self.assertNotIn("security", op)
                self.assertTrue({"401", "403", "404", "default"} <= op["responses"].keys())
                if "events" in route or "history" in route:
                    param = resolve(op["parameters"][-1]["$ref"]).contents
                    self.assertEqual(param["name"], "after" if "history" in route else "Last-Event-ID")
        submission = GATEWAY_OPENAPI["components"]["requestBodies"]["QualifiedSubmission"]["content"][
            "application/json"
        ]
        check(submission["example"], submission["schema"]["$ref"], GATEWAY_URI)
        self.assert_invalid(
            submission["schema"]["$ref"],
            [
                submission["example"] | {"task_id": value}
                for value in ("review", "review~", "Review~doc", "review~.doc", "review~" + "x" * 250)
            ],
            GATEWAY_URI,
        )
        error = GATEWAY_OPENAPI["components"]["responses"]["BadSubmission"]["content"]["application/json"]["example"]
        for body in (error, {"detail": "Service unavailable"}):
            check(body, "#/components/schemas/TaskError", GATEWAY_URI)
        self.assert_invalid(
            "#/components/schemas/TaskError",
            [{"error": without(error["error"], "request_id")}, {"detail": False}],
            GATEWAY_URI,
        )
        for path in ("/tasks", INTERACTION_PATH, "/tasks/{task_id}/cancel"):
            self.assertTrue({"409", "503"} <= OPENAPI["paths"][path]["post"]["responses"].keys())

    def test_coordinator_approval_and_read_only_graph(self):
        operation = PREVIEW["paths"]["/api/tasks/{id}/interactions"]["post"]
        command = operation["requestBody"]["content"]["application/json"]["example"]
        receipt = operation["responses"]["202"]["content"]["application/json"]["example"]
        ref = "#/components/schemas/PortableInstruction"
        check(command, ref, PREVIEW_URI)
        self.assert_invalid(
            ref,
            [
                without(command, "question_id"),
                without(command, "expected_revision"),
                command | {"interaction_id": "approve-1"},
                command | {"input": {"approved": "yes"}},
                command | {"prompt": "yes"},
            ],
            PREVIEW_URI,
        )
        waiting, feedback, finalizing, done = sdk_examples("/history/{task_id}")["review"]["value"]["events"]
        state = waiting["meta"]["interaction"]
        self.assertEqual(command["question_id"], state["question"]["id"])
        self.assertEqual(command["expected_revision"], state["revision"])
        self.assertIn(command["action"], state["allowed_actions"])
        self.assertEqual(command["interaction_id"], receipt["interaction_id"])
        self.assertEqual(receipt["task_id"], done["task_id"])
        self.assertEqual(feedback["meta"]["interaction"]["interaction_id"], receipt["interaction_id"])
        self.assertEqual(feedback["meta"]["interaction"]["disposition"], "applied")
        for event in (waiting, feedback, finalizing):
            self.assertNotIn("result", event)
        self.assertEqual(done["result"], {"text": "Solar energy"})
        report = self.catalog["report"]
        review = self.catalog["review"]
        nodes = [
            {"id": "check", "service": "review", "payload": {"text": "Solar energy"}},
            {"id": "document", "service": "report", "payload": {}, "depends_on": ["check"]},
        ]
        check_workflow(nodes, self.catalog)
        external = report | {"service_profile": report["service_profile"] | {"side_effects": "external"}}
        with self.assertRaises(ValueError):
            check_workflow(nodes, self.catalog | {"report": external})
        self.assert_invalid(
            self.catalog_ref,
            [
                {"planner_enabled": False, "services": [bad]}
                for bad in (
                    report | {"interaction": report["interaction"] | {"actions": review["interaction"]["actions"]}},
                    review | {"conversation": self.catalog["search"]["conversation"]},
                    report | {"feature_flags": ["relayna.interactions.v1"]},
                )
            ],
            PREVIEW_URI,
        )


class BridgeTests(SchemaTests):
    status = "#/components/schemas/StatusEvent"
    interactive = "#/components/schemas/InteractiveStatusEvent"

    def setUp(self):
        self.event = {
            "task_id": "ship~42",
            "event_id": "evt-a",
            "timestamp": "2026-12-18T01:00:00Z",
            "spec_version": "1.0",
        }

    def test_bridge_metadata(self):
        for api in (OPENAPI, GATEWAY_OPENAPI):
            self.assertEqual(api["info"]["version"], "1.2.0")
        running = self.event | {"status": "running"}
        failed = self.event | {"status": "failed"}
        check(running | {"meta": {"future": True}}, self.status)
        for phase in ("requesting", "submitting", "reconciling", "polling", "dispatching"):
            check(running | {"meta": {"bridge": {"phase": phase}}}, self.status)
        waiting = {"phase": "waiting", "progress": 0}
        stream = {"phase": "streaming", "sequence": 1, "delta": " part"}
        failure = {"code": "outcome_unknown"}
        for bridge in (waiting, waiting | {"progress": 100}, stream):
            check(running | {"meta": {"bridge": bridge}}, self.status)
            self.assert_invalid(self.status, [failed | {"meta": {"bridge": bridge}}])
        check(failed | {"meta": {"bridge": failure}}, self.status)
        self.assert_invalid(
            self.status,
            [
                failed | {"meta": {"bridge": bad}}
                for bad in (
                    {"code": "upstream said no"},
                    failure | {"retryable": True},
                    failure | {"handle": "private"},
                    failure | {"phase": "dispatching"},
                    failure | {"response": {}},
                )
            ],
        )
        bad_updates = [
            None,
            {},
            failure,
            {"phase": "unknown"},
            {"phase": "waiting"},
            {"phase": "polling", "progress": 5},
            stream | {"delta": ""},
            stream | {"delta": 1},
            stream | {"token": "private"},
            without(stream, "sequence"),
            without(stream, "delta"),
            stream | {"phase": "requesting"},
            *(waiting | {"progress": n} for n in (-1, 101, 1.5, True)),
            *(stream | {"sequence": n} for n in (0, -1, 1.2, "2")),
        ]
        self.assert_invalid(self.status, [running | {"meta": {"bridge": bad}} for bad in bad_updates])
        self.assert_invalid(
            self.status,
            [
                running
                | {
                    "meta": {
                        "bridge": stream,
                        "interaction": {"revision": 0},
                        "conversation": {"partial": True, "sequence": 1},
                    },
                    "result": {"text": " part"},
                },
                self.event | {"status": "completed", "meta": {"bridge": stream}},
            ],
        )

    def test_effect_status_requires_current_interaction_revision(self):
        for status, bridge, fields in (
            ("running", {"phase": "dispatching"}, {}),
            ("completed", None, {"result": {"text": "Shipment scheduled"}}),
            ("failed", {"code": "approval_denied"}, {}),
        ):
            meta = {"bridge": bridge} if bridge else {}
            event = self.event | fields | {"status": status, "meta": meta}
            check(event, self.status)
            check(event | {"meta": meta | {"interaction": {"revision": 1}}}, self.interactive)
            self.assert_invalid(self.interactive, [event, event | {"meta": meta | {"interaction": {}}}])

    def test_discovery_keeps_unmarked_portable_services(self):
        ref = "schemas/service-capability.schema.json"
        examples = sdk_examples("/relayna/capabilities")
        marker = "relayna.bridge.v1"
        for backend in ("spooltail", "rabbitmq_redis"):
            for service in ("report", "review"):
                legacy = examples[f"{service}_{backend}"]["value"]
                self.assertNotIn("bridge", legacy)
                self.assertNotIn(marker, legacy["feature_flags"])
                check(legacy, ref)
                flags = legacy["feature_flags"] + [marker, "unrelated.v1"]
                marked = legacy | {"bridge": {"version": "1.0", "streaming": False}, "feature_flags": flags}
                check(marked, ref)
                self.assert_invalid(
                    ref, [without(marked, "bridge"), marked | {"feature_flags": legacy["feature_flags"]}]
                )
        stream = examples["bridge_stream"]["value"]
        check(stream, ref)
        check_portable_forms(stream)
        descriptor, profile = stream["bridge"], stream["service_profile"]
        self.assertTrue(descriptor["streaming"])
        invalid = [
            stream | {"bridge": bad}
            for bad in (
                None,
                {},
                without(descriptor, "streaming"),
                without(descriptor, "version"),
                descriptor | {"version": "2.0"},
                descriptor | {"streaming": 1},
                descriptor | {"url": "https://private.invalid"},
            )
        ]
        for name in ("standard", "translate_spooltail"):
            caps = examples[name]["value"]
            invalid.append(caps | {"bridge": descriptor, "feature_flags": caps["feature_flags"] + [marker]})
        for change in ({"output": "sources"}, {"bridge": descriptor}, {"backend": "spooltail"}):
            invalid.append(stream | {"service_profile": profile | change})
        for flag in ("relayna.service.v1", "relayna.task_history.v1", "relayna.cancel.v1"):
            invalid.append(stream | {"feature_flags": [f for f in stream["feature_flags"] if f != flag]})
        self.assert_invalid(ref, invalid)

    def test_websocket_subscription_and_control_frames(self):
        ws = OPENAPI["x-relayna-status-websocket"]
        self.assertEqual(ws["path"], "/ws/{task_id}")
        for document in (OPENAPI, GATEWAY_OPENAPI):
            self.assertFalse(any("/ws/" in path for path in document["paths"]))
        subscribe = ws["subscriptionSchema"]["$ref"]
        task = {"task_id": "reports~nov"}
        check(task, subscribe)
        check(task | {"after": "a" * 512}, subscribe)
        self.assert_invalid(
            subscribe,
            [
                {},
                {"task_id": "../other"},
                task | {"token": "private"},
                *(task | {"after": value} for value in ("", None, 7, "a\nb", "a" * 513)),
            ],
        )
        ref = ws["messageSchema"]["$ref"]
        ready, status, gap, error = SCHEMAS["status-websocket.schema.json"]["examples"]
        for frame in (ready, status, gap, error):
            check(frame, ref)
            self.assert_invalid(ref, [frame | {"id": "wrong"}, without(frame, "event"), without(frame, "data")])
        check({"event": "gap", "data": {"earliest_event_id": None}}, ref)
        self.assert_invalid(
            ref,
            [
                ready | {"event": "subscribe"},
                ready | {"data": {"event_id": "bad"}},
                status | {"data": without(status["data"], "event_id")},
                status | {"data": []},
                gap | {"data": {}},
                gap | {"data": {"earliest_event_id": ""}},
                gap | {"data": gap["data"] | {"event_id": "bad"}},
                error | {"data": {"error": "private detail"}},
                error | {"data": error["data"] | {"id": "bad"}},
            ],
        )

    def test_websocket_reuses_sse_and_history_events(self):
        history = sdk_examples("/history/{task_id}")["report"]["value"]
        first, last = history["events"]
        media = OPENAPI["paths"]["/events/{task_id}"]["get"]["responses"]["200"]["content"]["text/event-stream"]
        stream = media["examples"]["report"]["value"]
        ws = OPENAPI["x-relayna-status-websocket"]
        check({"task_id": history["task_id"], "after": first["event_id"]}, ws["subscriptionSchema"]["$ref"])
        frames = []
        for kind, cursor, data in parse_sse(stream):
            frame = {"event": kind, "data": data}
            check(frame, ws["messageSchema"]["$ref"])
            self.assertEqual(cursor, data.get("event_id"))
            frames.append(frame)
        self.assertEqual(frames, [{"event": "ready", "data": {}}, {"event": "status", "data": last}])

    def test_agent_binding_is_separate_and_restricted_to_eligible_services(self):
        binding = OPENAPI["x-relayna-mcp-tasks"]
        self.assertEqual(binding["path"], "/mcp")
        self.assertEqual(binding["extension"], "io.modelcontextprotocol/tasks")
        self.assertEqual(binding["protocolVersion"], "2026-07-28")
        self.assertIn(binding["protocolVersion"], binding["specification"])
        self.assertCountEqual(
            binding["operations"], ["server/discover", "tools/list", "tools/call", "tasks/get", "tasks/cancel"]
        )
        for document in (OPENAPI, GATEWAY_OPENAPI):
            self.assertNotIn("/mcp", document["paths"])

        ref = "#/x-relayna-mcp-tasks/serviceProfileSchema"
        examples = sdk_examples("/relayna/capabilities")
        for backend in ("spooltail", "rabbitmq_redis"):
            profile = examples[f"report_{backend}"]["value"]["service_profile"]
            check(profile, ref)
            for change in (
                {"mode": "interactive"},
                {"mode": "conversational"},
                {"side_effects": "external"},
                {"output": "sources"},
                {"cancellation": False},
            ):
                candidate = profile | change
                check(candidate, "schemas/service-profile.schema.json")
                self.assert_invalid(ref, [candidate])
            self.assert_invalid(ref, [without(profile, key) for key in profile])


def bridge_preview(events):
    """Check contiguous, possibly redelivered deltas in append order for one task."""
    parts = []
    for event in events:
        bridge = event.get("meta", {}).get("bridge", {})
        if bridge.get("phase") != "streaming":
            continue
        sequence, delta = bridge["sequence"], bridge["delta"]
        if sequence == len(parts) + 1:
            parts.append(delta)
        elif not 1 <= sequence <= len(parts) or parts[sequence - 1] != delta:
            raise ValueError("Incomplete or inconsistent Bridge preview")
    return "".join(parts)


class BridgeTraceTests(SchemaTests):
    def setUp(self):
        self.traces = json.loads((CONTRACT / "examples" / "bridge-1.2.0.json").read_text(encoding="utf-8"))

    def check_response(self, instance, sdk_schema, gateway_response):
        check(instance, f"#/components/schemas/{sdk_schema}")
        response = GATEWAY_OPENAPI["components"]["responses"][gateway_response]
        check(instance, response["content"]["application/json"]["schema"]["$ref"], GATEWAY_URI)

    def check_trace(self, case, history):
        request = case["submission"]
        task_id = request["task_id"]
        check(request, "#/components/schemas/TaskSubmission")
        check(request, "#/components/schemas/QualifiedSubmission", GATEWAY_URI)
        self.check_response(case["receipt"], "TaskAccepted", "Accepted")
        self.assertEqual(case["receipt"]["task_id"], task_id)
        self.check_response(history, "TaskHistory", "History")
        events = history["events"]
        self.assertEqual(history["count"], len(events))
        self.assertEqual(history["task_id"], task_id)
        self.assertEqual({event["task_id"] for event in events}, {task_id})
        self.assertEqual(len({event["event_id"] for event in events}), len(events))
        terminals = [e for e in events if e["status"] in {"completed", "failed", "cancelled"}]
        self.assertEqual(terminals, [events[-1]])
        self.check_response({"task_id": task_id, "event": events[-1]}, "TaskStatus", "Latest")

    def test_qualified_stream_from_submission_to_terminal_replay(self):
        self.assertEqual(self.traces["collection"], OPENAPI["info"]["version"])
        stream = self.traces["stream"]
        self.check_trace(stream, stream["history"])
        profile = sdk_examples("/relayna/capabilities")["bridge_stream"]["value"]["service_profile"]
        Draft202012Validator(profile["input_schema"]).validate(stream["submission"]["payload"])
        first, second, last = stream["history"]["events"]
        self.assertEqual(stream["after"], first["event_id"])
        self.assertEqual(first, SCHEMAS["status-websocket.schema.json"]["examples"][1]["data"])
        media = OPENAPI["paths"]["/events/{task_id}"]["get"]["responses"]["200"]["content"]["text/event-stream"]
        replay = parse_sse(media["examples"]["bridge_stream"]["value"])
        self.assertEqual(
            replay, [("ready", None, {}), ("status", second["event_id"], second), ("status", last["event_id"], last)]
        )
        for frame in stream["websocket"]:
            check(frame, "schemas/status-websocket.schema.json")
        self.assertEqual(stream["websocket"], [{"event": kind, "data": data} for kind, _, data in replay])
        self.assertEqual(bridge_preview([first, first, second, last]), last["result"]["text"])
        self.assertEqual(last["result"]["text"], "November report")
        conflict = first | {"meta": {"bridge": first["meta"]["bridge"] | {"delta": "changed"}}}
        for incomplete in ([second], [second, first], [first, conflict]):
            with self.assertRaises(ValueError):
                bridge_preview(incomplete)

    def test_effect_decision_receipt_and_rejected_sdk_1190_shapes(self):
        case = self.traces["effect"]
        waiting, feedback, receipt = case["waiting"], case["feedback"], case["received"]
        question = waiting["meta"]["interaction"]
        applied = feedback["meta"]["interaction"]
        self.check_response(receipt, "InteractionReceipt", "QualifiedInteractionReceived")
        self.assertEqual(receipt["task_id"], case["submission"]["task_id"])
        self.assertEqual(applied["interaction_id"], receipt["interaction_id"])
        self.assertEqual(applied["disposition"], "applied")
        self.assertEqual(applied["revision"], question["revision"] + 1)
        for approved, branch in ((True, "approved"), (False, "denied")):
            command = case["decision"] | {"input": {"approved": approved}}
            check(command, "#/components/schemas/InteractionRequest")
            self.assertEqual(command["interaction_id"], receipt["interaction_id"])
            self.assertEqual(command["question_id"], question["question"]["id"])
            self.assertEqual(command["expected_revision"], question["revision"])
            events = [waiting, feedback, *case[branch]]
            self.check_trace(case, {"task_id": receipt["task_id"], "count": len(events), "events": events})
            for event in events:
                check(event, "#/components/schemas/InteractiveStatusEvent")
            for event in case[branch]:
                self.assertEqual(event["meta"]["interaction"]["revision"], applied["revision"])
                missing = event | {"meta": without(event["meta"], "interaction")}
                self.assert_invalid("#/components/schemas/InteractiveStatusEvent", [missing])
        self.assertEqual([e["status"] for e in case["approved"]], ["running", "completed"])
        self.assertEqual([e["status"] for e in case["denied"]], ["failed"])
        self.assertEqual(case["denied"][0]["meta"]["bridge"]["code"], "approval_denied")
