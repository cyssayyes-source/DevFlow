"""Caller identity types are checked before actual successor send/retry proofs."""

import asyncio
from copy import deepcopy
import unittest

from devflow.agent.dispatch import require_dispatch_position
from devflow.agent.graph_adapter import GraphConflict
from devflow.infrastructure.checkpoints.sqlite import open_checkpoint_store
from tests.agent import test_compaction_adopted_run as support


class SuccessorExecutionIdentityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = support.AdoptedSuccessorTests()
        self.base.addCleanup = self.addCleanup
        self.base.setUp()
        self.f = self.base.f

    async def asyncSetUp(self):
        asyncio.get_running_loop().slow_callback_duration = 10

    async def check_identity(self, saver, identity, link, *, outcome=None):
        driver = self.f.runtime.driver
        original = await self.f.rows(saver)
        receipts = tuple(self.f.runtime.db.execute("SELECT * FROM receipts ORDER BY key"))
        for field, value in (("execution_epoch", True), ("execution_epoch", 1.0),
                             ("state_schema_version", 11.0)):
            malformed = deepcopy(identity)
            object.__setattr__(malformed, field, value)
            self.assertEqual(malformed, identity)
            with self.subTest(field=field, type=type(value).__name__):
                with self.assertRaises(GraphConflict):
                    await driver.verify_successor_step(malformed, link, outcome=outcome)
        result = await driver.verify_successor_step(identity, link, outcome=outcome)
        self.assertEqual(result, require_dispatch_position(identity))
        self.assertEqual(await self.f.rows(saver), original)
        self.assertEqual(tuple(self.f.runtime.db.execute("SELECT * FROM receipts ORDER BY key")), receipts)

    async def test_send_proof_rejects_equal_valued_invalid_identity_types(self):
        f = self.f
        checked = []
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.send_boundary(saver)

            async def probe(identity, link):
                await self.check_identity(saver, identity, link)
                checked.append(True)

            f.runtime.probe = probe
            await f.advance(saver, position)
            self.assertEqual(checked, [True])
            self.assertEqual(len(f.runtime.successor_attempts), 1)

    async def test_retry_proof_rejects_equal_valued_invalid_identity_types(self):
        f = self.f
        checked = []
        f.runtime.successor_retry = True
        original = f.runtime.resolve_model_retry
        async with open_checkpoint_store(f.path) as saver:
            position = await self.base.send_boundary(saver)
            position = await f.advance(saver, position)
            self.assertEqual(position.tasks[-1].node, "retry_gate")

            async def resolve(identity, step, outcome):
                await self.check_identity(saver, identity, f.runtime.link, outcome=outcome)
                checked.append(True)
                return await original(identity, step, outcome)

            f.runtime.resolve_model_retry = resolve
            position = await f.advance(saver, position)
            self.assertEqual(checked, [True])
            self.assertEqual(position.tasks[-1].node, "retry_gate")
            self.assertEqual(len(f.runtime.successor_attempts), 1)
