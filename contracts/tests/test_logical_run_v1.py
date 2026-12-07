"""Creation limits are explicit, not a legacy budget with enlarged defaults."""

from copy import deepcopy
import unittest

from contracts.logical_run_v1 import MAX_REQUEST_BYTES, decode_logical_request, encode_logical_request
from contracts.validation import ContractError, validate


def request():
    return {"contract_version": "logical-run.v1", "text": "Read A\U0001f680e\u0301",
            "execution_mode": "controlled_local",
            "model": {"provider_id": "openai", "model_id": "offline-test",
                      "api_profile": "openai.responses.v1", "configuration_ref": "provider"},
            "execution_limits": {"mode": "loop_only.v1", "max_loops": 4},
            "source_message_ids": ["source_two", "source_one"]}


class LogicalRunContractTests(unittest.TestCase):
    def test_round_trip_preserves_text_selection_and_source_order(self):
        for provider, api in (("openai", "openai.responses.v1"), ("deepseek", "deepseek.chat-completions.v1")):
            value = request()
            value["model"].update(provider_id=provider, api_profile=api)
            original = deepcopy(value)
            for maximum in (1, 9007199254740991):
                original["execution_limits"]["max_loops"] = maximum
                before = deepcopy(original)
                encoded = encode_logical_request(original)
                self.assertEqual(decode_logical_request(encoded), original)
                self.assertEqual(encode_logical_request(decode_logical_request(encoded)), encoded)
                self.assertEqual(original, before)
        value = request()
        value["text"] = "\u0001" * 16384
        value["source_message_ids"] = ["source_" + str(index) + "a" * 100 for index in range(100)]
        self.assertLess(len(encode_logical_request(value)), MAX_REQUEST_BYTES)

    def test_loop_limit_rejects_coercion_missing_mode_and_unsafe_values(self):
        for limit in (0, -1, True, False, 1.0, "1", None, 9007199254740992):
            value = request()
            value["execution_limits"]["max_loops"] = limit
            with self.subTest(limit=limit), self.assertRaises(ContractError):
                encode_logical_request(value)
        for limits in ({"max_loops": 1}, {"mode": "budget.v1", "max_loops": 1},
                       {"mode": "loop_only.v1", "max_loops": 1, "max_attempts_per_step": 100}):
            with self.subTest(limits=limits), self.assertRaises(ContractError):
                encode_logical_request(request() | {"execution_limits": limits})

    def test_closed_shape_provider_pair_and_explicit_configuration_are_required(self):
        bad = [request() | {"budget": {}}, request() | {"deadline_at": None},
               request() | {"contract_version": "logical-run.v2"},
               request() | {"execution_mode": "isolated_container"},
               request() | {"source_message_ids": ["source", "source"]}]
        for key in request():
            if key != "source_message_ids":
                bad.append({name: value for name, value in request().items() if name != key})
        for model in ({key: value for key, value in request()["model"].items() if key != "configuration_ref"},
                      request()["model"] | {"api_profile": "deepseek.chat-completions.v1"},
                      request()["model"] | {"credential": "do-not-echo"},
                      request()["model"] | {"adapter_version": "caller-choice"}):
            bad.append(request() | {"model": model})
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ContractError) as raised:
                encode_logical_request(value)
            self.assertEqual(raised.exception.code, "LOGICAL_RUN_REQUEST_INVALID")
            self.assertNotIn("do-not-echo", str(raised.exception))

    def test_decode_rejects_duplicate_members_utf8_and_size_without_body_echo(self):
        valid = encode_logical_request(request())
        for raw in (b"", b"[]", b"null", bytearray(valid), b"\xff",
                    valid[:-1] + b',"text":"do-not-echo"}',
                    valid.replace(b'"max_loops":4', b'"max_loops":4e0'),
                    valid.replace(b'"max_loops":4', b'"max_loops":4,"max_loops":4'),
                    valid + b" " * MAX_REQUEST_BYTES):
            with self.subTest(length=len(raw)), self.assertRaises(ContractError) as raised:
                decode_logical_request(raw)
            self.assertEqual(raised.exception.code, "LOGICAL_RUN_REQUEST_INVALID")
            self.assertNotIn("do-not-echo", str(raised.exception))

    def test_old_and_new_creation_do_not_accept_each_other(self):
        with self.assertRaises(ContractError):
            validate("api.schema.json", request(), "CreateRunRequest", version=2)
        old = {key: value for key, value in request().items() if key not in ("contract_version", "execution_limits")}
        old["budget"] = {"max_model_attempts": 5, "max_attempts_per_step": 2, "max_total_tokens": 5000,
                         "max_output_tokens_per_attempt": 1000, "max_active_seconds": 60,
                         "deadline_seconds": 120, "max_graph_steps": 20}
        validate("api.schema.json", old, "CreateRunRequest", version=2)
        with self.assertRaises(ContractError):
            encode_logical_request(old)


if __name__ == "__main__":
    unittest.main()
