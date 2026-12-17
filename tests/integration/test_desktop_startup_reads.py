"""Original named-tool composition bounds reads and closes them before Listening."""

import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from contracts.desktop_v1 import desktop_to_json
from devflow.bootstrap import run_desktop
from devflow.runtime.desktop_agent import prepare_desktop_agent
from devflow.runtime.desktop_execution import compose_desktop_execution
from tests.api.test_desktop import startup


class ListeningReached(Exception):
    pass


@unittest.skipUnless(os.name == "nt", "Actual Windows desktop owners and catalog")
class DesktopStartupReadTests(unittest.IsolatedAsyncioTestCase):
    async def test_named_composition_reuses_reads_and_closes_them_before_listening(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        connections = []
        writers = []

        def prepare(database, *args, **kwargs):
            connect = database._connect

            def tracked(*, readonly=False):
                connection = connect(readonly=readonly)
                if not readonly:
                    writers.append(connection)
                return connection

            with patch.object(database, "_connect", tracked):
                return prepare_desktop_agent(database, *args, **kwargs)

        def compose(*args, **kwargs):
            database = kwargs["database"]
            connect = database._connect

            def tracked(*, readonly=False):
                connection = connect(readonly=readonly)
                if readonly:
                    connections.append(connection)
                return connection

            with patch.object(database, "_connect", tracked):
                execution = compose_desktop_execution(*args, **kwargs)
                self.assertIs(execution.owner.sources.skill_sources, kwargs["skill_sources"])
                return execution

        def listening(*args, **kwargs):
            self.assertGreater(len(connections), 0)
            self.assertLessEqual(len(connections), 3)
            self.assertGreater(len(writers), 0)
            self.assertLessEqual(len(writers), 4)
            for connection in [*connections, *writers]:
                with self.assertRaises(sqlite3.ProgrammingError):
                    connection.execute("SELECT 1")
            raise ListeningReached

        with patch("devflow.runtime.desktop_agent.prepare_desktop_agent", prepare), patch(
                "devflow.runtime.desktop_execution.compose_desktop_execution", compose), patch(
                "devflow.bootstrap.write_listening_pipe", listening):
            with self.assertRaises(ListeningReached):
                await run_desktop(directory, desktop_to_json("StartupRequest", startup(
                    required_capabilities=["desktop-profiles.v3", "desktop-generation.v2",
                                           "logical-observation.v2", "run.control"])),
                    logical_tools_agent=True)
