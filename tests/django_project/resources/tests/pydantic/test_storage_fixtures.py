from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from django.test import TestCase

from datagrowth.registry import Tag
from datagrowth.django.resources.models import ResourceStorageModel
from datagrowth.django.resources.testing import StorageFixturesMixin

from resources.models import ResourceStorage


FIXTURE_LABEL = "resources/storage-fixtures-mock.json"


class StorageFixturesCase(StorageFixturesMixin, TestCase):
    __test__ = False  # only a vehicle for the mixin methods

    storage_fixtures = {FIXTURE_LABEL: ResourceStorage}

    def test_nothing(self) -> None:
        pass


def create_row(hash_: str, metadata: dict[str, Any] | None = None) -> ResourceStorage:
    return ResourceStorage.objects.create(
        type=Tag(category="resource", value="djangostorageresourcemock"),
        hash=hash_,
        signature={"uri": f"example.com/{hash_}"},
        metadata=metadata or {},
    )


@pytest.fixture
def fixture_directory(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    def get_storage_fixture_path(label: str, model: type[ResourceStorageModel]) -> Path:
        return tmp_path / label

    monkeypatch.setattr(StorageFixturesCase, "get_storage_fixture_path", get_storage_fixture_path)
    return tmp_path


def read_fixture(fixture_directory: Path) -> dict[str, dict[str, Any]]:
    records = json.loads((fixture_directory / FIXTURE_LABEL).read_text(encoding="utf-8"))
    return {record["pk"]: record for record in records}


def test_storage_fixtures_follow_snapshots_config() -> None:
    assert StorageFixturesCase.is_recording_storage_fixtures() is False


def test_storage_fixture_path_is_in_app_fixtures() -> None:
    path = StorageFixturesMixin.get_storage_fixture_path(FIXTURE_LABEL, ResourceStorage)
    assert path == Path(__file__).parents[2] / "fixtures" / "resources" / "storage-fixtures-mock.json"


@pytest.mark.django_db
def test_record_storage_fixtures_writes_rows(fixture_directory: Path) -> None:
    row = create_row("1", {"page": 1})

    StorageFixturesCase.record_storage_fixtures()

    records = read_fixture(fixture_directory)
    assert list(records.keys()) == [str(row.id)]
    record = records[str(row.id)]
    assert record["model"] == "resources.resourcestorage"
    assert record["fields"]["type"] == "resource:djangostorageresourcemock"
    assert record["fields"]["hash"] == "1"
    assert record["fields"]["metadata"] == {"page": 1}


@pytest.mark.django_db
def test_record_storage_fixtures_merges_by_primary_key(fixture_directory: Path) -> None:
    first = create_row("1")
    first_id = first.id
    StorageFixturesCase.record_storage_fixtures()
    first.delete()  # another test that records into the same file doesn't have this row
    second = create_row("2")
    StorageFixturesCase.record_storage_fixtures()
    second.metadata = {"updated": True}
    second.save()

    StorageFixturesCase.record_storage_fixtures()

    records = read_fixture(fixture_directory)
    assert list(records.keys()) == [str(first_id), str(second.id)]
    assert records[str(second.id)]["fields"]["metadata"] == {"updated": True}


@pytest.mark.django_db
def test_load_storage_fixtures_loads_rows(fixture_directory: Path) -> None:
    row_id = create_row("1", {"page": 1}).id
    StorageFixturesCase.record_storage_fixtures()
    ResourceStorage.objects.all().delete()

    StorageFixturesCase.load_storage_fixtures()

    loaded = ResourceStorage.objects.get(id=row_id)
    assert loaded.type == Tag(category="resource", value="djangostorageresourcemock")
    assert loaded.metadata == {"page": 1}


@pytest.mark.django_db
def test_load_storage_fixtures_requires_recorded_fixtures(fixture_directory: Path) -> None:
    with pytest.raises(FileNotFoundError, match="DjangoStorage"):
        StorageFixturesCase.load_storage_fixtures()


@pytest.mark.django_db
def test_set_up_test_data_loads_fixtures_when_not_recording(fixture_directory: Path) -> None:
    row_id = create_row("1").id
    StorageFixturesCase.record_storage_fixtures()
    ResourceStorage.objects.all().delete()

    StorageFixturesCase.setUpTestData()

    assert ResourceStorage.objects.filter(id=row_id).exists()


@pytest.mark.django_db
def test_set_up_test_data_skips_fixtures_when_recording(fixture_directory: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    create_row("1")
    StorageFixturesCase.record_storage_fixtures()
    ResourceStorage.objects.all().delete()
    monkeypatch.setattr(StorageFixturesCase, "is_recording_storage_fixtures", classmethod(lambda cls: True))

    StorageFixturesCase.setUpTestData()

    assert ResourceStorage.objects.exists() is False


@pytest.mark.django_db
def test_tear_down_records_only_when_recording(fixture_directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    create_row("1")
    case = StorageFixturesCase("test_nothing")

    case.tearDown()
    assert (fixture_directory / FIXTURE_LABEL).exists() is False

    monkeypatch.setattr(StorageFixturesCase, "is_recording_storage_fixtures", classmethod(lambda cls: True))
    case.tearDown()
    assert (fixture_directory / FIXTURE_LABEL).exists() is True
