"""Loaded-source checks only; compaction selection/publication remain disabled."""

from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import unittest

from devflow.context.builder import canonical_bytes
from devflow.context.compaction_sources import (
    CompactionSourceError, MAX_EXCERPT_BYTES, MAX_ORIGINAL_BYTES, MAX_QUOTATION_BYTES,
    prepare_compaction_sources,
)
from devflow.runtime.ports.compaction_sources import CompactionLeafSource, SourceExcerpt, SourceQuotation
from devflow.runtime.ports.context import SourceGuard, SourceVersion


NOW = datetime(2026, 12, 8, tzinfo=timezone.utc)
CONTEXT = {"run_id": "run", "workspace_id": "workspace", "execution_epoch": 1,
           "context_revision": 2, "based_input_seq": 3}


def fixture(contents=None):
    originals = contents or (
        CompactionLeafSource("source_a", "message", "prefix \u4fdd\u7559 e\u0301\r\n suffix".encode()),
        CompactionLeafSource("source_b", "tool_result", b"execution unknown; not verified"),
    )
    sources = tuple(sorted((SourceVersion(value.source_id, "workspace", 1, 1,
        sha256(value.original).hexdigest()) for value in originals), key=lambda value: value.source_id))
    guard = SourceGuard("assembly", sha256(canonical_bytes(CONTEXT)).hexdigest(),
        sha256(canonical_bytes([asdict(value) for value in sources])).hexdigest(), "a" * 64, sources)
    return dict(source_guard=guard, context=deepcopy(CONTEXT), current_sources=sources,
        originals=originals, excerpts=tuple(SourceExcerpt("excerpt_" + str(index), value.source_id,
            0, len(value.original)) for index, value in enumerate(originals)), server_now=NOW)


class CompactionSourceTests(unittest.TestCase):
    def reject(self, arguments):
        with self.assertRaises(CompactionSourceError) as raised:
            prepare_compaction_sources(**arguments)
        self.assertEqual(raised.exception.code, "COMPACTION_SOURCE_INVALID")
        self.assertEqual(str(raised.exception), "Compaction source material rejected")

    def test_exact_utf8_quotes_preserve_newlines_combining_characters_and_source(self):
        arguments = fixture()
        original = arguments["originals"][0].original
        quoted_bytes = "\u4fdd\u7559 e\u0301\r\n".encode()
        start = original.index(quoted_bytes)
        arguments["quotations"] = (SourceQuotation("quote", "excerpt_0", start, start + len(quoted_bytes)),)
        before = deepcopy(arguments)
        result = prepare_compaction_sources(**arguments)
        self.assertEqual(arguments, before)
        self.assertEqual(result.source_guard, arguments["source_guard"])
        self.assertEqual(result.excerpts[0].text.encode(), original)
        self.assertEqual(result.excerpts[0].source_size_bytes, len(original))
        self.assertEqual(result.excerpts[0].source, arguments["current_sources"][0])
        self.assertEqual(result.quotations[0].text.encode(), quoted_bytes)
        self.assertEqual(result.quotations[0].sha256, sha256(quoted_bytes).hexdigest())
        self.assertEqual(result, prepare_compaction_sources(**deepcopy(arguments)))
        with self.assertRaises(FrozenInstanceError):
            result.excerpts[0].text = "replacement"

    def test_authorized_excerpt_order_is_preserved_and_bound_in_digest(self):
        arguments = fixture()
        original = prepare_compaction_sources(**arguments)
        self.assertEqual(original, prepare_compaction_sources(**{
            **arguments, "originals": tuple(reversed(arguments["originals"])),
        }))
        reordered = prepare_compaction_sources(**{**arguments, "excerpts": tuple(reversed(arguments["excerpts"]))})
        self.assertEqual(reordered.excerpts, tuple(reversed(original.excerpts)))
        self.assertNotEqual(reordered.material_sha256, original.material_sha256)
        new_guard = replace(arguments["source_guard"], manifest_sha256="b" * 64)
        self.assertNotEqual(prepare_compaction_sources(**{**arguments, "source_guard": new_guard}).material_sha256,
                            original.material_sha256)

    def test_source_freshness_scope_versions_and_context_are_rechecked(self):
        arguments = fixture()
        original = arguments["current_sources"][0]
        for source in (replace(original, status="stale"), replace(original, validity_version=2),
                       replace(original, version=2), replace(original, sha256="0" * 64),
                       replace(original, workspace_id="foreign"),
                       replace(original, expires_at=NOW.isoformat())):
            self.reject({**arguments, "current_sources": (source, *arguments["current_sources"][1:])})
        for field, value in (("run_id", "foreign"), ("workspace_id", "foreign"), ("execution_epoch", 2),
                             ("context_revision", 3), ("based_input_seq", 4)):
            self.reject({**arguments, "context": {**arguments["context"], field: value}})
        expiring = replace(original, expires_at=(NOW + timedelta(seconds=1)).isoformat())
        sources = (expiring, arguments["current_sources"][1])
        guard = replace(arguments["source_guard"], sources=sources,
            source_validity_digest=sha256(canonical_bytes([asdict(value) for value in sources])).hexdigest())
        updated = {**arguments, "source_guard": guard, "current_sources": sources}
        prepare_compaction_sources(**updated)
        self.reject({**updated, "server_now": NOW + timedelta(seconds=1)})
        self.reject({**updated, "server_now": NOW.replace(tzinfo=None)})

    def test_original_hash_and_whole_original_utf8_are_required(self):
        arguments = fixture()
        first = arguments["originals"][0]
        self.reject({**arguments, "originals": (replace(first, original=first.original + b"changed"),
                                               arguments["originals"][1])})
        invalid = fixture((CompactionLeafSource("source", "file", b"valid prefix\xff"),))
        invalid["excerpts"] = (SourceExcerpt("excerpt", "source", 0, 5),)
        self.reject(invalid)

    def test_complete_guard_leaf_and_excerpt_sets_reject_duplicates_and_orphans(self):
        arguments = fixture()
        for originals in ((), arguments["originals"][:1],
                          (arguments["originals"][0],) * 2,
                          (*arguments["originals"], CompactionLeafSource("foreign", "file", b"foreign"))):
            self.reject({**arguments, "originals": originals})
        for excerpts in ((), arguments["excerpts"][:1], (arguments["excerpts"][0],) * 2,
                         (replace(arguments["excerpts"][0], source_id="foreign"), arguments["excerpts"][1])):
            self.reject({**arguments, "excerpts": excerpts})
        self.reject({**arguments, "current_sources": arguments["current_sources"][:1]})

    def test_excerpt_ranges_are_exact_nonoverlapping_utf8_and_adjacent_ranges_are_allowed(self):
        arguments = fixture((CompactionLeafSource("source", "message", "ab\u4e2dcd".encode()),))
        for start, end in ((True, 2), (0, 2.0), (-1, 2), (0, 0), (2, 3), (3, 5), (0, 99)):
            with self.subTest(start=start, end=end):
                self.reject({**arguments, "excerpts": (SourceExcerpt("one", "source", start, end),)})
        self.reject({**arguments, "excerpts": (SourceExcerpt("one", "source", 0, 5),
                                                 SourceExcerpt("two", "source", 2, 7))})
        adjacent = (SourceExcerpt("first", "source", 0, 2), SourceExcerpt("second", "source", 2, 7))
        result = prepare_compaction_sources(**{**arguments, "excerpts": adjacent})
        self.assertEqual("".join(value.text for value in result.excerpts), "ab\u4e2dcd")

    def test_quotes_must_name_an_original_excerpt_and_remain_inside_its_byte_span(self):
        arguments = fixture((CompactionLeafSource("source", "message", "ab\u4e2dcd".encode()),))
        arguments["excerpts"] = (SourceExcerpt("original", "source", 2, 7),)
        for quote in (SourceQuotation("quote", "missing", 2, 5), SourceQuotation("quote", "original", 0, 2),
                      SourceQuotation("quote", "original", 2, 8), SourceQuotation("quote", "original", 3, 5),
                      SourceQuotation("quote", "original", 2, 3), SourceQuotation("quote", "original", 2.0, 5),
                      SourceQuotation("quote", "original", 5, 5)):
            self.reject({**arguments, "quotations": (quote,)})
        first = SourceQuotation("first", "original", 2, 5)
        for second in (replace(first, quote_id="duplicate_span"), replace(first, start_byte=5, end_byte=7)):
            self.reject({**arguments, "quotations": (first, second)})
        result = prepare_compaction_sources(**{**arguments, "quotations": (first,)})
        self.assertEqual(result.quotations[0].text, "\u4e2d")

    def test_allocation_limits_apply_before_material_can_escape(self):
        arguments = fixture((CompactionLeafSource("source", "file", b"x" * (MAX_ORIGINAL_BYTES + 1)),))
        arguments["excerpts"] = (SourceExcerpt("small", "source", 0, 1),)
        self.reject(arguments)
        self.reject(fixture((CompactionLeafSource("source", "file", b"x" * (MAX_EXCERPT_BYTES + 1)),)))
        arguments = fixture((CompactionLeafSource("source", "file", b"x" * (MAX_QUOTATION_BYTES + 1)),))
        self.reject({**arguments, "quotations": (SourceQuotation("too_large", "excerpt_0", 0,
                                                               MAX_QUOTATION_BYTES + 1),)})
        # JSON escaping is measured too; raw UTF-8 bytes alone do not bound the material.
        self.reject(fixture((CompactionLeafSource("source", "file", b"\x00" * MAX_EXCERPT_BYTES),)))
        arguments = fixture()
        self.reject({**arguments, "excerpts": (arguments["excerpts"][0],) * 257})
        self.reject({**arguments, "quotations": (SourceQuotation("quote", "excerpt_0", 0, 1),) * 257})

    def test_leaf_kind_and_process_local_types_cannot_enable_recursive_or_opaque_sources(self):
        arguments = fixture()
        for kind in ("summary", "continuation", "reasoning", "credential", None):
            self.reject({**arguments, "originals": (
                replace(arguments["originals"][0], kind=kind), arguments["originals"][1],
            )})
        for key in ("originals", "excerpts", "current_sources"):
            self.reject({**arguments, key: list(arguments[key])})
        self.reject({**arguments, "originals": (asdict(arguments["originals"][0]), arguments["originals"][1])})
        self.reject({**arguments, "originals": (
            replace(arguments["originals"][0], original=bytearray(b"mutable")), arguments["originals"][1],
        )})

    def test_malformed_id_and_content_errors_do_not_echo_loaded_text(self):
        arguments = fixture()
        for identifier in ("", " ", "x" * 257, "bad\ud800", None):
            self.reject({**arguments, "excerpts": (
                replace(arguments["excerpts"][0], excerpt_id=identifier), arguments["excerpts"][1],
            )})
        self.reject({**arguments, "source_guard": replace(arguments["source_guard"], source_validity_digest="0" * 64)})


if __name__ == "__main__":
    unittest.main()
