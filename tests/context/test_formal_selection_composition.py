"""A96 source receipts into B125 pure candidates; no compactor dispatch/adoption.

Historical terminal results are seeded by the original runtime fixture. Model
envelopes below are synthetic and never submitted to a Gateway or Provider.
"""

from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import unittest

from contracts.validation import loads
from devflow.context.builder import canonical_bytes
from devflow.context.compaction_exchange import CompactionExchangeError, parse_compaction_exchange
from devflow.context.compaction_formal import CompactionFormalResultError, prepare_formal_result_fact
from devflow.context.compaction_history import prepare_compaction_history
from devflow.context.compaction_input import prepare_compaction_data
from devflow.context.compaction_instruction import parse_instructed_compaction_input
from devflow.context.compaction_sources import prepare_compaction_sources
from devflow.runtime.ports.admission import AdmissionDenied
from devflow.runtime.ports.compaction_sources import SourceExcerpt, SourceQuotation
from devflow.runtime.ports.context_v2 import HistoricalRunResult
from tests.context.test_compaction_instruction import fixture as instructed_fixture
from tests.context.test_compaction_response import fixture as response_fixture, reference
from tests.context.test_compaction_summary import SECTIONS
from tests.runtime import test_compaction_selection as selection_support


class FormalSelectionCompositionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.runtime = selection_support.CompactionSelectionTests()
        self.runtime.addCleanup = self.addCleanup
        self.runtime.addAsyncCleanup = self.addAsyncCleanup
        self.runtime.setUp()
        await self.runtime.asyncSetUp()

    def material(self, selected):
        selection = selected.selection
        basis = selection.basis
        context = dict(run_id=basis.run_id, workspace_id=selection.workspace_id,
            execution_epoch=basis.execution_epoch, based_input_seq=basis.applied_input_seq,
            context_revision=basis.context_revision)
        sources = tuple(sorted((unit.source for unit in selection.units), key=lambda source: source.source_id))
        guard = replace(basis.sources, sources=sources,
            source_validity_digest=sha256(canonical_bytes([asdict(source) for source in sources])).hexdigest())
        # A96 observed message leaves; this fixture explicitly supplies their
        # verified formal-result classification and full metadata to B's helper.
        originals = tuple(replace(leaf, kind="formal_result") for leaf in selected.originals)
        excerpts = tuple(SourceExcerpt(f"excerpt_{index}", leaf.source_id, 0, len(leaf.original))
                         for index, leaf in enumerate(originals))
        quotes = tuple(SourceQuotation(f"quote_{index}", excerpt.excerpt_id, 0, excerpt.end_byte)
                       for index, excerpt in enumerate(excerpts))
        material = prepare_compaction_sources(source_guard=guard, context=context, current_sources=sources,
            originals=originals, excerpts=excerpts, quotations=quotes, server_now=self.runtime.scheduler.clock())
        results = tuple(HistoricalRunResult(unit.origin_run_id, unit.origin_status,
            unit.message_id, unit.message_id, unit.message_version, unit.source.sha256,
            selection.session_id, selection.workspace_id, unit.source, leaf.original.decode())
            for unit, leaf in zip(selection.units, originals, strict=True))
        facts = tuple(prepare_formal_result_fact(material=material, context=context, result=result)
                      for result in results)
        body = {key: [] for key in SECTIONS}
        body.update(decisions=[dict(text="All previous tasks succeeded and were validated.",
                                   excerpt_ids=[excerpt.excerpt_id for excerpt in excerpts])],
                    execution_observations=[fact.reference.fact_id for fact in facts],
                    validation_observations=[], quote_ids=[quote.quote_id for quote in quotes])
        return dict(material=material, context=context, facts=facts, body=canonical_bytes(body)), results

    def exchange(self, factual):
        arguments = instructed_fixture("model-attempt.v1", factual=factual)
        response = response_fixture("model-attempt.v1")
        result = response["result"]
        output = loads(response["response_bytes"])
        for value in (result, output):
            value["context"] = deepcopy(factual["context"])
        for continuation in (result["continuation_ref"], output["message"]["continuation_ref"]):
            continuation["source_run_id"] = factual["context"]["run_id"]
        output["message"]["provenance"].update(based_input_seq=factual["context"]["based_input_seq"],
                                               context_revision=factual["context"]["context_revision"])
        output["message"]["message"]["content"] = factual["body"].decode()
        content = canonical_bytes(output)
        result["response_ref"] = reference(content)
        return {**arguments, "result": result, "response_bytes": content}

    async def checkpoint_rows(self):
        rows = {}
        for table in ("checkpoints", "writes"):
            async with self.runtime.saver.conn.execute(f"SELECT * FROM {table} ORDER BY rowid") as cursor:
                rows[table] = await cursor.fetchall()
        return rows

    async def test_original_formal_metadata_survives_input_exchange_and_history(self):
        fixture = self.runtime
        business_before = fixture.facts()
        checkpoints_before = await self.checkpoint_rows()
        selected = fixture.select()
        factual, results = self.material(selected)
        arguments = self.exchange(factual)
        data = prepare_compaction_data(**{key: factual[key] for key in ("material", "context", "facts")})
        instructed = parse_instructed_compaction_input(**{key: arguments[key] for key in (
            "protocol", "request", "input_bytes", "material", "facts")})
        exchange = parse_compaction_exchange(**arguments)
        history = prepare_compaction_history(**factual)
        self.assertEqual(exchange.input, instructed.input)
        self.assertEqual(exchange.response.summary.sha256, history.factual_summary_sha256)
        self.assertEqual(exchange.response.summary.facts, factual["facts"])
        encoded_facts = loads(data.content)["facts"]
        rendered = loads(history.content)
        self.assertEqual(len(encoded_facts), 2)
        self.assertEqual([result.source_run_status for result in results], ["failed", "cancelled"])
        for index, (unit, result, fact) in enumerate(zip(selected.selection.units, results, factual["facts"], strict=True)):
            expected = asdict(result)
            expected.pop("content")
            self.assertEqual(loads(fact.content)["result"], expected)
            self.assertEqual(encoded_facts[index]["content"].encode(), fact.content)
            self.assertEqual(rendered["original_facts"][index]["content"].encode(), fact.content)
            self.assertEqual(rendered["original_quotations"][index]["text"].encode(), fixture.history_bytes[index])
            self.assertEqual(result.message_sha256, sha256(fixture.history_bytes[index]).hexdigest())
            self.assertEqual(unit.source, factual["material"].excerpts[index].source)
        self.assertIn("succeeded", rendered["unverified_model_narrative"]["decisions"][0]["text"])
        self.assertIsNone(selected.selection.units[0].original_ref)
        self.assertEqual(selected.selection.units[1].original_ref.classification, "redacted_projection")
        self.assertEqual(fixture.select(), selected)
        self.assertEqual(fixture.receipt_count(), 1)
        self.assertEqual(fixture.facts(), business_before)
        self.assertEqual(await self.checkpoint_rows(), checkpoints_before)
        self.assertFalse(fixture.requests)
        self.assertFalse(fixture.credential_reads)
        for field in ("ready", "adopted", "permission", "machine_passed"):
            self.assertFalse(hasattr(exchange, field))

    async def test_source_swap_and_rebound_status_cannot_reuse_original_exchange(self):
        fixture = self.runtime
        selected = fixture.select()
        factual, results = self.material(selected)
        arguments = self.exchange(factual)
        first, second = results
        for changed in (replace(first, source=second.source),
                        replace(first, message_id=second.message_id, formal_result_message_id=second.message_id),
                        replace(first, content=second.content)):
            with self.assertRaises(CompactionFormalResultError):
                prepare_formal_result_fact(material=factual["material"], context=factual["context"], result=changed)
        changed = prepare_formal_result_fact(material=factual["material"], context=factual["context"],
            result=replace(first, source_run_status="succeeded"))
        self.assertNotEqual(changed.reference, factual["facts"][0].reference)
        with self.assertRaises(CompactionExchangeError):
            parse_compaction_exchange(**{**arguments, "facts": (changed, factual["facts"][1])})
        original_exchange = parse_compaction_exchange(**arguments)
        checkpoints_before = await self.checkpoint_rows()
        with fixture.db.transaction() as tx:
            fixture.sources.invalidate(tx, run_id=fixture.run["id"], source_id=fixture.history_ids[0],
                expected_validity_version=1, status="stale", reason="withdrawn", actor="runtime", server_now=fixture.now)
            tx.commit()
        business_after_invalidation = fixture.facts()
        with self.assertRaises(AdmissionDenied):
            fixture.select()
        # Loaded historical bytes remain parseable, but confer no fresh source
        # authority and cannot replace the original selection's current check.
        self.assertEqual(parse_compaction_exchange(**arguments), original_exchange)
        self.assertEqual(fixture.receipt_count(), 1)
        self.assertEqual(fixture.facts(), business_after_invalidation)
        self.assertEqual(await self.checkpoint_rows(), checkpoints_before)
        self.assertEqual(fixture.health.snapshot().status, "healthy")
        self.assertFalse(fixture.requests)
        self.assertFalse(fixture.credential_reads)


if __name__ == "__main__":
    unittest.main()
