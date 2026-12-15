"""Run-terminal proposals, conflict review, and opt-in cross-session recall."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from devflow.application.memory.candidates import MemoryCandidateService
from devflow.infrastructure.sqlite.repositories.memory_candidates import SqliteMemoryCandidateStore
from devflow.context.builder import ContextError, DeterministicContextBuilder, verify_source_guard
from tests.support.sqlite import fresh_database
from devflow.infrastructure.sqlite import SqliteDatabase, SqliteUnitOfWork
from devflow.memory import (
    MemoryAccess, MemoryConflict, MemoryContextSource, MemoryDetails,
    MemoryIntentRequired, MemoryNotFound, MemoryScope, MemoryScopeError, MemoryService, SensitiveMemoryError,
    SQLiteLongTermMemoryRetriever,
)
from devflow.memory.context_source import WorkspaceExperienceSource
from devflow.memory.service import verify_search_index
from devflow.memory.workspace_version import WorkspaceMemoryVersions
from devflow.runtime.ports.context import CapacityPolicy, SourceVersion
from tests.memory.candidate_fixture import CandidateRunFixture, STAMP
from tests.context.test_builder import CONTEXT, PROFILE, FixtureMeter, exposure, unit, wrapper


NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
ONE = MemoryScope("workspace", "workspace_one")
TWO = MemoryScope("workspace", "workspace_two")
ACCESS = MemoryAccess(workspace_ids=frozenset({ONE.id, TWO.id}))
VERSION = "a" * 64
CHANGED = "b" * 64
DETAILS = MemoryDetails("Python test discovery", "Use unittest discovery for the backend suite.", keywords="unittest")
CANDIDATE_MIGRATION = "0052_memory_candidates.sql"


class CandidateTests(CandidateRunFixture, unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = fresh_database(Path(directory.name) / "business.sqlite3")
        self.now = NOW
        self.clock = lambda: self.now
        self.review = MemoryCandidateService(SqliteMemoryCandidateStore(self.db), access=ACCESS, clock=self.clock)
        self.memory = MemoryService(self.db, access=ACCESS, clock=self.clock)
        self.source = MemoryContextSource(self.db, access=ACCESS, enabled=True, clock=self.clock)
        with self.db.transaction() as tx:
            for scope in (ONE, TWO):
                tx.execute(
                    "INSERT INTO workspaces VALUES (?, 'Project', ?, ?, ?)",
                    (scope.id, f"C:/{scope.id}", scope.id, STAMP),
                )
            tx.commit()

    def propose(self, run_id="run_prior", *, details=DETAILS, scope=ONE):
        return self.review.propose_from_run(
            scope=scope, run_id=run_id, details=details, workspace_sha256=VERSION, user_intent=True,
        )

    def approve(self, candidate, action="accept", *, key="accept", edited=None):
        return self.review.review(
            scope=candidate.scope, candidate_id=candidate.id, action=action, idempotency_key=key,
            edited=edited, user_intent=True,
        )

    def select(self, *, scope=ONE, version=VERSION, max_bytes=4096):
        return self.source.select(scope=scope, query="unittest", workspace_sha256=version, max_bytes=max_bytes)

    def test_only_committed_changes_notify_once_and_observer_failure_is_isolated(self):
        changes = []
        review = MemoryCandidateService(SqliteMemoryCandidateStore(self.db), access=ACCESS, clock=self.clock,
            on_commit=lambda scope: changes.append(self.memory.list(scope=scope)))
        self.make_run("run_prior")
        proposal = self.propose()
        request = dict(scope=ONE, candidate_id=proposal.id, action="accept",
                       idempotency_key="approved", user_intent=True)
        with patch.object(SqliteUnitOfWork, "commit", side_effect=RuntimeError("rollback")):
            with self.assertRaises(RuntimeError):
                review.review(**request)
        self.assertEqual(changes, [])
        record = review.review(**request)
        self.assertEqual(review.review(**request), record)
        self.assertEqual(changes, [(record,)])
        def fail(scope):
            raise OSError("unavailable")
        writer = MemoryService(self.db, access=ACCESS, clock=self.clock, on_commit=fail)
        with self.assertLogs("devflow.memory.service", level="WARNING"):
            writer.forget(scope=ONE, memory_id=record.memory_id, user_intent=True)
        self.assertEqual(self.memory.list(scope=ONE), ())

    def test_workspace_writes_notify_once_per_change(self):
        changes = []
        writer = MemoryService(self.db, access=ACCESS, clock=self.clock, on_commit=changes.append)
        for _ in range(2):
            record = writer.save(scope=ONE, kind="project_convention", details=DETAILS,
                                 idempotency_key="save", user_intent=True)
        target = dict(scope=ONE, memory_id=record.memory_id, user_intent=True)
        for _ in range(2):
            writer.revise(**target, expected_revision=1, details=replace(DETAILS, title="Updated"),
                          idempotency_key="revise")
        self.assertEqual(changes, [ONE, ONE])
        for _ in range(2):
            writer.revoke(**target, expected_revision=2)
        self.assertEqual(changes, [ONE] * 3)
        for _ in range(2):
            writer.forget(**target)
        self.assertEqual(changes, [ONE] * 4)

    def test_workspace_retriever_shares_planner_guards_and_preserves_authority(self):
        self.make_run("run_prior")
        versions = WorkspaceMemoryVersions(self.db, permitted=lambda _: True)
        source = WorkspaceExperienceSource(self.db, versions)
        retriever = SQLiteLongTermMemoryRetriever(source, access=ACCESS, enabled=True, clock=self.clock)
        with patch.object(versions, "_inspect", return_value={"note.txt": "a" * 64}) as inspect:
            version = versions.capture(ONE.id, ("note.txt",))
            proposal = self.review.propose_from_run(
                scope=ONE, run_id="run_prior", version=version, workspace_sha256=version.sha256,
                details=replace(DETAILS, expires_at=NOW + timedelta(days=1)), user_intent=True,
            )
            self.assertEqual(retriever.exact_search(scope=ONE, query="unittest"), ())
            saved = self.review.review(scope=ONE, candidate_id=proposal.id, action="accept",
                idempotency_key="accept", user_intent=True, version=version)
            exact, = retriever.exact_search(scope=ONE, query="UNITTEST")
            keyword, = retriever.keyword_search(scope=ONE, query="discovery")
            self.assertEqual(exact.selection_reason, "exact")
            self.assertEqual(keyword, replace(exact, selection_reason="fts_keyword"))
            self.assertEqual(source.select(ONE.id, "unittest", limit=1, now=NOW)[0].as_reference(), exact)
            self.assertEqual(retriever.exact_search(scope=ONE, query="discovery"), ())
            self.assertEqual(retriever.keyword_search(scope=ONE, query="backend"), ())
            self.assertEqual(retriever.keyword_search(scope=TWO, query="unittest"), ())
            self.assertEqual(retriever.keyword_search(scope=ONE, query="unittest", max_bytes=1), ())
            self.assertTrue(retriever.validate_selected(scope=ONE, selected=[exact], at=NOW))
            self.assertFalse(retriever.validate_selected(scope=ONE, selected=[keyword], at=NOW + timedelta(days=1)))
            for invalid in (replace(exact, content="changed"), replace(exact, validity_version=99),
                            replace(exact, revision=99), replace(exact, trust_label="confirmed")):
                self.assertFalse(retriever.validate_selected(scope=ONE, selected=[invalid], at=NOW))
            disabled = SQLiteLongTermMemoryRetriever(source, access=ACCESS)
            with patch.object(self.db, "snapshot", side_effect=AssertionError("Unexpected SQL")):
                self.assertEqual(disabled.keyword_search(scope=ONE, query="unittest"), ())
                self.assertEqual(disabled.exact_search(scope=ONE, query="unittest"), ())
                self.assertFalse(disabled.validate_selected(scope=ONE, selected=[exact], at=NOW))
                self.assertEqual(retriever.vector_search(scope=ONE, query="unittest"), ())
                with self.assertRaises(MemoryScopeError):
                    retriever.keyword_search(scope=MemoryScope("workspace", "other"), query="unittest")
            with self.db.transaction() as tx:
                tx.execute("DELETE FROM memory_records_fts")
                tx.commit()
            self.assertEqual(retriever.keyword_search(scope=ONE, query="unittest"), ())
            self.assertEqual(retriever.exact_search(scope=ONE, query="unittest"), (exact,))
            self.assertEqual(retriever.rebuild_index(), 1)
            self.assertEqual(retriever.keyword_search(scope=ONE, query="discovery"), (keyword,))
            self.assertEqual(self.memory.get(scope=ONE, memory_id=saved.memory_id), saved)
            inspect.return_value = {"note.txt": "b" * 64}
            self.assertFalse(retriever.validate_selected(scope=ONE, selected=[keyword], at=NOW))
            self.assertEqual(retriever.exact_search(scope=ONE, query="unittest"), ())
            inspect.return_value = {"note.txt": "a" * 64}
            self.memory.forget(scope=ONE, memory_id=saved.memory_id, user_intent=True)
            self.assertEqual(retriever.rebuild_index(), 0)
            self.assertFalse(retriever.validate_selected(scope=ONE, selected=[exact], at=NOW))

    def test_confirmation_recall_in_new_session_and_source_revalidation(self):
        self.make_run("run_prior", status="failed")
        self.make_run("run_new", status="queued")
        candidate = self.propose()
        self.assertEqual(self.propose(), candidate)
        self.assertEqual(candidate.source.run_status, "failed")
        self.assertEqual(candidate.source.validation_status, "not_run")
        self.assertEqual(self.review.list_pending(scope=ONE), (candidate,))
        self.assertEqual(self.memory.search(scope=ONE, query="unittest"), ())
        self.assertEqual(self.select(), ())
        accepted = self.approve(candidate)
        self.assertEqual(self.approve(candidate), accepted)
        self.assertEqual(self.review.origin_for(scope=ONE, memory_id=accepted.memory_id, revision=1), candidate.source)
        self.assertIsNone(self.review.origin_for(scope=TWO, memory_id=accepted.memory_id, revision=1))
        self.assertEqual(self.review.list_pending(scope=ONE), ())
        self.assertEqual(self.propose().status, "accepted")
        self.assertIsNone(self.propose().details)
        (item,) = self.select()
        self.assertEqual(item.memory_id, accepted.memory_id)
        self.assertEqual(item.source, candidate.source)
        self.assertEqual((item.selection_reason, item.trust_label, item.evidence_class),
                         ("exact", "reference_only", "user_asserted"))
        self.assertEqual(self.select(scope=TWO), ())
        self.assertEqual(self.select(version=CHANGED), ())
        self.assertEqual(self.select(max_bytes=10), ())
        self.assertTrue(self.source.validate(scope=ONE, workspace_sha256=VERSION, selected=(item,)))
        self.assertFalse(self.source.validate(scope=ONE, workspace_sha256=CHANGED, selected=(item,)))
        with self.db.transaction() as tx:
            tx.execute("UPDATE messages SET version=version+1 WHERE id=?", (item.source.result_message_id,))
            tx.commit()
        self.assertEqual(self.select(), ())
        self.assertFalse(self.source.validate(scope=ONE, workspace_sha256=VERSION, selected=(item,)))

    def test_uncommitted_or_cross_workspace_outcomes_are_unavailable(self):
        self.make_run("run_queued", status="queued")
        self.make_run("run_missing_event", with_event=False)
        self.make_run("run_foreign", scope=TWO)
        self.make_run("run_prior", status="cancelled")
        for identity in ("run_queued", "run_missing_event", "run_foreign"):
            with self.subTest(identity=identity), self.assertRaises(MemoryNotFound):
                self.propose(identity)
        with self.assertRaises(MemoryIntentRequired):
            self.review.propose_from_run(scope=ONE, run_id="run_prior", details=DETAILS, workspace_sha256=VERSION)
        with self.assertRaises(SensitiveMemoryError):
            self.propose(details=replace(DETAILS, content="password=fixture_secret"))
        candidate = self.propose()
        self.assertEqual(candidate.source.run_status, "cancelled")
        with self.assertRaises(MemoryIntentRequired):
            self.review.review(scope=ONE, candidate_id=candidate.id, action="accept", idempotency_key="x")
        with self.assertRaises(MemoryNotFound):
            self.review.review(scope=TWO, candidate_id=candidate.id, action="accept",
                               idempotency_key="x", user_intent=True)
        foreign = MemoryCandidateService(SqliteMemoryCandidateStore(self.db), access=MemoryAccess(workspace_ids=frozenset({TWO.id})))
        with self.assertRaises(MemoryScopeError):
            foreign.list_pending(scope=ONE)

    def test_replace_conflict_updates_revision_and_forget_blocks_retry(self):
        self.make_run("run_prior")
        self.make_run("run_next")
        accepted = self.approve(self.propose())
        old = self.select()
        proposed = replace(DETAILS, content="Use unittest with the repository root as the top-level directory.")
        candidate = self.propose("run_next", details=proposed)
        self.assertEqual(candidate.review, "conflict")
        self.assertEqual(candidate.related, (accepted.memory_id, 1))
        with self.assertRaises(MemoryConflict):
            self.approve(candidate, key="unsupported")
        revised = self.approve(candidate, "replace", key="replace")
        self.assertEqual((revised.memory_id, revised.revision), (accepted.memory_id, 2))
        self.assertEqual(self.memory.get(scope=ONE, memory_id=revised.memory_id, revision=1).status, "superseded")
        self.assertFalse(self.source.validate(scope=ONE, workspace_sha256=VERSION, selected=old))
        (item,) = self.select()
        self.assertEqual((item.revision, item.content), (2, proposed.content))
        self.memory.forget(scope=ONE, memory_id=revised.memory_id, user_intent=True)
        with self.assertRaises(MemoryNotFound):
            self.approve(candidate, "replace", key="replace")
        self.assertIsNone(self.review.origin_for(scope=ONE, memory_id=revised.memory_id, revision=1))
        self.assertIsNone(self.propose("run_next", details=proposed).details)
        self.assertEqual(self.select(), ())

    def test_duplicate_and_reject_keep_candidate_payload_out_of_storage(self):
        self.make_run("run_prior")
        self.make_run("run_repeat")
        self.make_run("run_rejected")
        accepted = self.approve(self.propose())
        duplicate = self.propose("run_repeat")
        self.assertEqual(duplicate.review, "duplicate")
        self.assertIsNone(self.approve(duplicate, "keep_existing", key="duplicate"))
        self.assertEqual(self.memory.search(scope=ONE, query="unittest"), (accepted,))
        another = self.propose("run_rejected", details=replace(DETAILS, content="Another choice"))
        self.assertIsNone(self.approve(another, "reject", key="reject"))
        self.assertEqual(self.review.list_pending(scope=ONE), ())
        with self.db.snapshot() as reader:
            self.assertEqual(reader.execute("SELECT count(*) FROM memory_candidates WHERE content IS NOT NULL")
                             .fetchone()[0], 0)

    def test_forget_existing_also_removes_pending_conflict(self):
        self.make_run("run_prior")
        self.make_run("run_conflict")
        accepted = self.approve(self.propose())
        details = replace(DETAILS, content="Other unittest settings.")
        pending = self.propose("run_conflict", details=details)
        self.assertEqual(pending.review, "conflict")
        self.memory.forget(scope=ONE, memory_id=accepted.memory_id, user_intent=True)
        self.assertEqual(self.review.list_pending(scope=ONE), ())
        self.assertIsNone(self.propose("run_conflict", details=details).details)
        with self.assertRaises(MemoryConflict):
            self.approve(pending, "keep_both", key="keep-both")

    def test_keep_both_with_edit_and_later_forget_both(self):
        changes = []
        self.review = MemoryCandidateService(SqliteMemoryCandidateStore(self.db), access=ACCESS, clock=self.clock, on_commit=changes.append)
        self.make_run("run_prior")
        self.make_run("run_alternative")
        self.make_run("run_remove")
        accepted = self.approve(self.propose())
        competing = replace(DETAILS, content="Use unittest with a narrower suite.")
        conflict = self.propose("run_alternative", details=competing)
        edited = replace(competing, title="Targeted Python tests")
        alternative = self.approve(conflict, "keep_both", key="keep-both", edited=edited)
        self.assertNotEqual(alternative.memory_id, accepted.memory_id)
        self.assertEqual(alternative.title, edited.title)
        self.assertEqual({item.memory_id for item in self.select()}, {accepted.memory_id, alternative.memory_id})
        duplicate = self.propose("run_remove", details=DETAILS)
        self.assertIsNone(self.approve(duplicate, "forget_both", key="forget-both"))
        self.assertIsNone(self.approve(duplicate, "forget_both", key="forget-both"))
        self.assertEqual(changes, [ONE] * 3)
        self.assertEqual(tuple(item.memory_id for item in self.select()), (alternative.memory_id,))

    def test_flag_disabled_has_zero_database_calls_and_expiry_invalidates_selected(self):
        self.make_run("run_prior")
        accepted = self.approve(self.propose(details=replace(DETAILS, expires_at=NOW + timedelta(seconds=1))))
        frozen = self.select()
        self.assertEqual(len(frozen), 1)
        disabled = MemoryContextSource(self.db, access=ACCESS)
        with patch.object(self.db, "snapshot", side_effect=AssertionError("unexpected database read")):
            self.assertEqual(disabled.select(scope=ONE, query="unittest", workspace_sha256=VERSION), ())
            self.assertFalse(disabled.validate(scope=ONE, workspace_sha256=VERSION, selected=frozen))
        self.memory.set_recall_enabled(scope=ONE, enabled=False, idempotency_key="stop", user_intent=True)
        self.assertEqual(self.select(), ())
        self.assertFalse(self.source.validate(scope=ONE, workspace_sha256=VERSION, selected=frozen))
        self.memory.set_recall_enabled(scope=ONE, enabled=True, idempotency_key="start", user_intent=True)
        self.now = NOW + timedelta(seconds=1)
        self.assertEqual(self.select(), ())
        self.assertFalse(self.source.validate(scope=ONE, workspace_sha256=VERSION, selected=frozen))
        self.assertEqual(self.memory.get(scope=ONE, memory_id=accepted.memory_id).status, "active")

    def test_existing_context_capacity_and_guard_accept_only_current_source_identity(self):
        self.make_run("run_prior")
        self.approve(self.propose())
        (item,) = self.select()
        source = item.source_version()
        goal = SourceVersion("source_goal", ONE.id, 1, 1, "0" * 64)
        context = CONTEXT | {"workspace_id": ONE.id}
        builder = DeterministicContextBuilder(FixtureMeter())
        optional = unit("memory_reference", 1, messages=[wrapper(content="Optional source fixture." * 3)],
                        mandatory=False, priority=1, sources=(source.source_id,))
        inputs = dict(
            assembly_id="assembly_memory_test", context=context, model_profile=PROFILE, role="actor",
            units=(unit(), optional), sources=(goal, source), exposure=exposure(), server_now=NOW,
        )
        accepted = builder.build(**inputs, capacity=CapacityPolicy(1000, 1000, 10, 10))
        clipped = builder.build(**inputs, capacity=CapacityPolicy(60, 60, 10, 10))
        self.assertIn(source, accepted.source_guard.sources)
        self.assertNotIn(source, clipped.source_guard.sources)
        verify_source_guard(accepted.source_guard, context=context, current_sources=(goal, source), server_now=NOW)
        self.memory.revoke(scope=ONE, memory_id=item.memory_id, expected_revision=1, user_intent=True)
        current = (goal, *(entry.source_version() for entry in self.select()))
        with self.assertRaises(ContextError) as error:
            verify_source_guard(accepted.source_guard, context=context, current_sources=current, server_now=NOW)
        self.assertEqual(error.exception.code, "CONTEXT_SOURCE_STALE")

    def test_failed_review_commit_preserves_candidate_and_leaves_no_active_revision(self):
        self.make_run("run_prior")
        candidate = self.propose()
        with patch.object(SqliteUnitOfWork, "commit", side_effect=sqlite3.OperationalError("injected")):
            with self.assertRaises(sqlite3.OperationalError):
                self.approve(candidate)
        self.assertEqual(self.select(), ())
        self.assertEqual(self.memory.search(scope=ONE, query="unittest"), ())
        self.assertEqual(self.review.list_pending(scope=ONE), (candidate,))
        self.assertIsNotNone(self.approve(candidate))

    def test_b1_record_and_index_survive_b2_upgrade(self):
        root = self.db.path.parent
        prior_migrations = root / "prior"
        shutil.copytree(
            self.db.migrations_dir, prior_migrations,
            ignore=lambda _, names: [name for name in names if name.endswith(".sql") and name >= CANDIDATE_MIGRATION],
        )
        prior_db = SqliteDatabase(root / "prior.sqlite3", migrations_dir=prior_migrations)
        version = prior_db.initialize()
        with prior_db.transaction() as tx:
            tx.execute("INSERT INTO workspaces VALUES (?, 'Project', 'C:/fixture', '1:2', ?)", (ONE.id, STAMP))
            tx.commit()
        prior_memory = MemoryService(prior_db, access=ACCESS, clock=self.clock)
        original = prior_memory.save(
            scope=ONE, kind="project_convention", details=DETAILS, idempotency_key="prior", user_intent=True,
        )
        upgraded = SqliteDatabase(prior_db.path, migrations_dir=self.db.migrations_dir)
        self.assertGreaterEqual(upgraded.initialize(), version + 1)
        with upgraded.snapshot() as reader:
            self.assertEqual(upgraded.inspect_migration_history(reader)[version][1], CANDIDATE_MIGRATION)
        self.assertEqual(MemoryService(upgraded, access=ACCESS, clock=self.clock).search(scope=ONE, query="unittest"),
                         (original,))
        self.assertEqual(MemoryCandidateService(SqliteMemoryCandidateStore(upgraded), access=ACCESS).list_pending(scope=ONE), ())

    def test_pending_candidate_survives_file_binding_migration(self):
        self.make_run("run_prior")
        candidate = self.propose()
        root = self.db.path.parent
        prior_migrations = root / "candidate-schema-52"
        prior_migrations.mkdir()
        for migration in self.db.migrations_dir.glob("*.sql"):
            if migration.name <= CANDIDATE_MIGRATION:
                shutil.copy2(migration, prior_migrations)
        prior_db = SqliteDatabase(root / "candidate-schema-52.sqlite3", migrations_dir=prior_migrations)
        self.assertEqual(prior_db.initialize(), 52)
        with self.db.snapshot() as reader:
            rows = {table: reader.execute(f"SELECT * FROM {table}").fetchall()
                    for table in ("workspaces", "sessions", "runs", "messages", "run_events", "memory_candidates")}
        with prior_db.transaction() as tx:
            tx.execute("PRAGMA defer_foreign_keys=ON")
            for table, records in rows.items():
                for record in records:
                    columns = {column[1] for column in tx.execute(f"PRAGMA table_info({table})")}
                    fields = [field for field in record.keys() if field in columns]
                    tx.execute(f"INSERT INTO {table} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})",
                               tuple(record[field] for field in fields))
            tx.commit()

        broken_migrations = root / "candidate-schema-53-broken"
        shutil.copytree(self.db.migrations_dir, broken_migrations)
        with (broken_migrations / "0053_memory_candidate_files.sql").open("a", encoding="utf-8") as script:
            script.write("\nSELECT * FROM missing_candidate_migration_probe;\n")
        with self.assertRaises(sqlite3.OperationalError):
            SqliteDatabase(prior_db.path, migrations_dir=broken_migrations).initialize()
        with prior_db.snapshot() as reader:
            self.assertEqual(reader.execute("PRAGMA user_version").fetchone()[0], 52)
            self.assertEqual(reader.execute("SELECT count(*) FROM memory_candidates").fetchone()[0], 1)
            self.assertIsNone(reader.execute("SELECT name FROM sqlite_master WHERE name='memory_candidate_files'").fetchone())

        upgraded = SqliteDatabase(prior_db.path, migrations_dir=self.db.migrations_dir)
        self.assertGreaterEqual(upgraded.initialize(), 53)
        reopened = SqliteDatabase(upgraded.path, migrations_dir=self.db.migrations_dir)
        self.assertEqual(reopened.initialize(), upgraded.initialize())
        review = MemoryCandidateService(SqliteMemoryCandidateStore(reopened), access=ACCESS, clock=self.clock)
        memory = MemoryService(reopened, access=ACCESS, clock=self.clock)
        self.assertEqual(review.list_pending(scope=ONE), (candidate,))
        self.assertEqual(review.list_pending(scope=TWO), ())
        self.assertEqual(memory.search(scope=ONE, query="unittest"), ())
        accepted = review.review(scope=ONE, candidate_id=candidate.id, action="accept",
                                 idempotency_key="upgrade-accept", user_intent=True)
        self.assertIsNotNone(accepted)
        self.assertEqual(memory.search(scope=ONE, query="unittest"), (accepted,))
        self.assertEqual(review.list_pending(scope=ONE), ())
        verify_search_index(reopened)
        versions = WorkspaceMemoryVersions(reopened, permitted=lambda *_: True)
        experience = WorkspaceExperienceSource(reopened, versions)
        self.assertEqual(experience.select(ONE.id, "unittest", limit=2, now=NOW), ())
