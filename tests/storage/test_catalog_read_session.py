"""Run committed-source and artifact corruption regressions with read reuse."""

from tests.storage import test_catalog_artifacts, test_tool_metadata


class CatalogReadSessionTests(test_catalog_artifacts.CatalogArtifactTests):
    def setUp(self):
        super().setUp()
        self.enterContext(self.db.read_session())


class MetadataReadSessionTests(test_tool_metadata.ToolMetadataTests):
    def setUp(self):
        super().setUp()
        self.enterContext(self.database.read_session())
