from pathlib import Path

import pytest
from django.test import TestCase

from datagrowth.django.resources.testing import StorageFixturesMixin

from vendors.models import ApacheResourceStorage, DjangoPdfContentResource


class TestDjangoPdfContentResource(StorageFixturesMixin, TestCase):

    storage_fixtures = {"resources/apache-storage.json": ApacheResourceStorage}

    @staticmethod
    def extract_structure() -> DjangoPdfContentResource:
        return DjangoPdfContentResource().extract(mode="structure", file=Path("data/media/test.pdf"))

    def assert_loaded_from_database(self, resource: DjangoPdfContentResource) -> None:
        assert resource.signature is not None
        row = ApacheResourceStorage.objects.get(type=resource.type, hash=str(resource.signature.hash))
        self.assertEqual(resource.id, row.id)

    @pytest.mark.snapshots
    def test_extract_with_semantics(self) -> None:
        structure = self.extract_structure()
        structure.close()
        semantics = structure.next()
        assert semantics is not None
        semantics = semantics.extract()
        semantics.close()

        if structure.storage is not None and structure.storage.config.snapshots:
            pytest.skip("Snapshots mode enabled: assertions disabled for snapshot recording.")

        self.assert_loaded_from_database(structure)
        self.assert_loaded_from_database(semantics)
        assert structure.signature is not None and semantics.signature is not None
        self.assertEqual(structure.status, 200)
        self.assertEqual(semantics.status, 200)
        self.assertEqual(structure.signature.headers["X-Tika-PDFextractMarkedContent"], "false")
        self.assertEqual(semantics.signature.headers["X-Tika-PDFextractMarkedContent"], "true")
        self.assertIn("pdf_id", structure.metadata)  # test.pdf has no xmpMM:DocumentID, so the value is None
        self.assertEqual(semantics.metadata["pdf_id"], structure.metadata["pdf_id"])
        _, structure_content = structure.content
        _, semantics_content = semantics.content
        self.assertNotEqual(semantics_content["X-TIKA:content"], structure_content["X-TIKA:content"])

    def test_update_persists(self) -> None:
        structure = self.extract_structure()
        self.assert_loaded_from_database(structure)
        _, content = structure.content
        structure.metadata["alternative_content"] = content["X-TIKA:content"]
        assert structure.storage is not None and structure.signature is not None
        structure.storage.config.update({"allow_save": True})
        structure.close()

        rows = ApacheResourceStorage.objects.filter(type=structure.type, hash=str(structure.signature.hash))
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().id, structure.id)
        refreshed = self.extract_structure()
        self.assertEqual(refreshed.id, structure.id)
        self.assertEqual(refreshed.metadata["alternative_content"], content["X-TIKA:content"])
