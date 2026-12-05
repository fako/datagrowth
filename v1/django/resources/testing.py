import json
from pathlib import Path
from typing import Any, ClassVar

from django.core import serializers
from django.core.management import call_command

from datagrowth.registry import DATAGROWTH_REGISTRY
from datagrowth.django.resources.models import ResourceStorageModel
from datagrowth.django.resources.storage import DjangoStorage


class StorageFixturesMixin:
    """
    Keeps the ResourceStorageModel rows that DjangoStorage Resources save as Django fixtures.

    Normally the fixtures get loaded before the tests, so that extract loads Resources from the database.
    When the storage records snapshots nothing gets loaded,
    extract runs live, and after each test the rows of every listed model get merged into its fixture file
    by primary key.
    Fixture files live in the fixtures directory of the model's app.
    """

    storage_fixtures: ClassVar[dict[str, type[ResourceStorageModel]]] = {}

    @classmethod
    def is_recording_storage_fixtures(cls) -> bool:
        storage = DATAGROWTH_REGISTRY.get_storage(DjangoStorage.tag)
        return bool(storage.config.snapshots)

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()  # type: ignore[misc]
        if not cls.is_recording_storage_fixtures():
            cls.load_storage_fixtures()

    def tearDown(self) -> None:
        if self.is_recording_storage_fixtures():
            self.record_storage_fixtures()
        super().tearDown()  # type: ignore[misc]

    @classmethod
    def load_storage_fixtures(cls) -> None:
        for label, model in cls.storage_fixtures.items():
            fixture_path = cls.get_storage_fixture_path(label, model)
            if not fixture_path.exists():
                raise FileNotFoundError(
                    f"DjangoStorage fixture {fixture_path} doesn't exist."
                )
            call_command("loaddata", str(fixture_path), verbosity=0)

    @classmethod
    def get_storage_fixture_path(cls, label: str, model: type[ResourceStorageModel]) -> Path:
        return Path(model._meta.app_config.path, "fixtures", label)

    @classmethod
    def record_storage_fixtures(cls) -> None:
        for label, model in cls.storage_fixtures.items():
            fixture_path = cls.get_storage_fixture_path(label, model)
            records: dict[tuple[str, str], dict[str, Any]] = {}
            if fixture_path.exists():
                for record in json.loads(fixture_path.read_text(encoding="utf-8")):
                    records[(record["model"], str(record["pk"]))] = record
            for record in json.loads(serializers.serialize("json", model.objects.all())):
                records[(record["model"], str(record["pk"]))] = record
            if not records:
                continue
            fixture_path.parent.mkdir(parents=True, exist_ok=True)
            fixture_path.write_text(json.dumps(list(records.values()), indent=4) + "\n", encoding="utf-8")
