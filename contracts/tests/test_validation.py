import unittest

from contracts.validation import ContractError, _check_json, loads, validate


class ValidationTests(unittest.TestCase):
    def test_every_unicode_scalar_and_surrogate_preserve_json_acceptance(self):
        for start in range(0, 0x110000, 256):
            text = "".join(chr(point) for point in range(start, start + 256))
            if 0xD800 <= start < 0xE000:
                for character in text:
                    with self.assertRaisesRegex(ContractError, "Unpaired Unicode surrogate"):
                        _check_json({"key": "prefix" + character + "suffix"})
                    with self.assertRaises(ContractError):
                        _check_json({character: "value"})
            else:
                _check_json({text: [text]})
        self.assertEqual(loads('"\\ud83d\\ude00"'), "\U0001f600")

    def test_unicode_scan_keeps_depth_and_payload_redaction_boundaries(self):
        text = "private-token-example" + "\u4e2d\u6587" * 10000
        for invalid in ("\ud800" + text, text + "\udfff", text + "\ud800\udc00"):
            with self.assertRaises(ContractError) as error:
                _check_json(invalid)
            self.assertNotIn("private-token-example", str(error.exception))
        nested = text
        for _ in range(64):
            nested = [nested]
        _check_json(nested)
        with self.assertRaisesRegex(ContractError, "JSON nesting limit"):
            _check_json([nested])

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
