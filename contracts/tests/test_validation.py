import unittest

from contracts.validation import ContractError, loads, validate


class ValidationTests(unittest.TestCase):
    def test_rejects_ambiguous_or_non_json_data(self):
        for text in ('{"x": 1, "x": 2}', '{"x": NaN}', '{"x": Infinity}', '{"x": 1e999}', '"\\ud800"', '{"\\udfff": 1}'):
            with self.subTest(text=text), self.assertRaises(ContractError):
                loads(text)
        for value in (float("nan"), float("inf"), {1: "value"}, (1, 2), object()):
            with self.subTest(value=type(value)), self.assertRaises(ContractError):
                validate("common.schema.json#/$defs/Counter", value)

    def test_timestamps_and_safe_integers_are_checked(self):
        validate("common.schema.json#/$defs/Timestamp", "2026-12-05T01:02:03+08:00")
        for value in ("2026-12-05T01:02:03", "2026-13-40T01:02:03Z"):
            with self.assertRaises(ContractError):
                validate("common.schema.json#/$defs/Timestamp", value)
        for value in (True, -1, 9007199254740992):
            with self.assertRaises(ContractError):
                validate("common.schema.json#/$defs/Counter", value)

    def test_validation_errors_do_not_echo_payload(self):
        secret = "private-token-example"
        with self.assertRaises(ContractError) as error:
            validate("common.schema.json#/$defs/Counter", secret)
        self.assertNotIn(secret, str(error.exception))


if __name__ == "__main__":
    unittest.main()
