from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar, Type
from unittest.mock import Mock

import pytest
import requests
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.db import connection
from django.test.utils import isolate_apps
from requests.models import Response
from requests.structures import CaseInsensitiveDict

from datagrowth.configuration import ConfigurationType
from datagrowth.exceptions import DGTemplateNotFound, DGTemplateRenderError
from datagrowth.registry import DATAGROWTH_REGISTRY, Tag
from datagrowth.resources.http.extractors.requests import RequestsExtractor
from datagrowth.resources.http.pydantic import HttpResource, HttpInputsValidator
from datagrowth.resources.protocols import ResourceStorageProtocol
from datagrowth.signatures import DataMode, InputsValidator
from datagrowth.django.resources.models import ResourceStorageModel
from datagrowth.django.resources.storage import DjangoStorage, get_storage_models, register_storage_models

from resources.models import ResourceStorage
from vendors.models import ApacheResourceStorage


class DjangoStorageResourceMockInputsValidator(HttpInputsValidator):
    POSITIONAL_NAMES: ClassVar[tuple[str, ...]] = ("method", "resource_type")

    resource_type: str
    slug: str
    page: str


class DjangoStorageResourceMock(HttpResource):

    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="resource_http_mock")
    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = DjangoStorageResourceMockInputsValidator
    STORAGE: ClassVar[Tag | None] = Tag(category="storage", value="django")

    URI_TEMPLATE: ClassVar[str] = "https://example.com/{}/{slug}"
    PARAMETERS: ClassVar[dict[str, str] | None] = {
        "source": "tests",
        "page": "{page}",
    }
    HEADERS: ClassVar[dict[str, str]] = {
        "Accept": "application/json"
    }
    MODE: ClassVar[DataMode] = DataMode.JSON

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": "Bearer super-secret-token"}

    def close_snapshot(self, storage: ResourceStorageProtocol) -> None:
        assert self.signature is not None
        storage.write(self.signature, "snapshot.txt", "snapshot of the response")


def make_response(status_code: int, body: bytes | str, headers: dict[str, str] | None = None) -> Response:
    response = Response()
    response.status_code = status_code
    response.headers = CaseInsensitiveDict(headers or {"content-type": "application/json"})
    response._content = body.encode("utf-8") if isinstance(body, str) else body  # noqa: SLF001
    return response


@pytest.fixture
def media_root(settings: Any, tmp_path: Path) -> Path:
    media_root = tmp_path / "media"
    settings.STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(media_root)},
        },
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
        },
    }
    return media_root


@pytest.fixture
def mocked_session() -> Mock:
    session = Mock(spec=requests.Session)
    real_session = requests.Session()
    session.prepare_request.side_effect = real_session.prepare_request
    return session


def make_resource(mocked_session: Mock) -> DjangoStorageResourceMock:
    resource = DjangoStorageResourceMock()
    assert isinstance(resource.extractor, RequestsExtractor)
    resource.extractor.set_session(mocked_session)
    resource.extractor.config.update({
        "backoff_delays": [],
        "requests_proxies": None,
        "requests_verify": True,
        "allow_redirects": True,
        "timeout": 30,
        "user_agent": "DataGrowth (test)",
    })
    return resource


@pytest.fixture
def resource(mocked_session: Mock) -> DjangoStorageResourceMock:
    return make_resource(mocked_session)


def configure_storage(resource: DjangoStorageResourceMock, root: Path, snapshots: bool = False,
                      allow_load: bool = True, allow_save: bool = True, project: Any = None) -> DjangoStorage:
    assert isinstance(resource.storage, DjangoStorage)
    resource.storage.config.update({
        "allow_read": True,
        "allow_write": True,
        "allow_save": allow_save,
        "allow_load": allow_load,
        "snapshots": snapshots,
        "directories": {
            "project": project,
            "tmp": str(root / "tmp"),
        },
    })
    return resource.storage


def get_directory(media_root: Path, resource: DjangoStorageResourceMock) -> Path:
    assert resource.signature is not None
    return media_root / "resources" / "djangostorageresourcemock" / str(resource.signature.hash)


# ==============================
# registration
# ==============================


def test_register_storage_models() -> None:
    assert register_storage_models() == {
        Tag(category="resource", value="djangostorageresourcemock"): ResourceStorage,
        Tag(category="resource", value="djangopdfcontentresource"): ApacheResourceStorage,
    }
    storage = DATAGROWTH_REGISTRY.get_storage("storage:django")
    assert isinstance(storage, DjangoStorage)
    assert storage.get_model(Tag(category="resource", value="djangopdfcontentresource")) is ApacheResourceStorage


def test_datagrowth_config_registers_django_storage() -> None:
    DATAGROWTH_REGISTRY.unregister_storage(DjangoStorage.tag)
    try:
        assert DjangoStorage.tag not in DATAGROWTH_REGISTRY.classes
        apps.get_app_config("datagrowth").load_storages()
        storage = DATAGROWTH_REGISTRY.get_storage("storage:django")
        assert isinstance(storage, DjangoStorage)
        assert storage.get_model(Tag(category="resource", value="djangostorageresourcemock")) is ResourceStorage
    finally:
        register_storage_models()


def test_get_storage_models_rejects_duplicate_tags() -> None:
    with isolate_apps("resources"):  # keeps the duplicate out of the app registry that other tests use
        class DuplicateResourceStorage(ResourceStorageModel):
            DGRESOURCES: list[Tag] | None = [Tag(category="resource", value="djangostorageresourcemock")]

            class Meta:
                app_label = "resources"

    with pytest.raises(ImproperlyConfigured, match="resources.ResourceStorage and resources.DuplicateResourceStorage"):
        get_storage_models([ResourceStorage, DuplicateResourceStorage])


def test_storage_rejects_unmapped_resource_types() -> None:
    storage = DATAGROWTH_REGISTRY.get_storage("storage:django")
    assert isinstance(storage, DjangoStorage)
    with pytest.raises(ImproperlyConfigured, match="No ResourceStorageModel lists resource:unmapped in DGRESOURCES"):
        storage.get_model(Tag(category="resource", value="unmapped"))


# ==============================
# extract
# ==============================


@pytest.mark.django_db
def test_extract_close_saves_resource_as_row(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                             tmp_path: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    configure_storage(resource, root=tmp_path)
    resource.config.update({"user_agent": "DataGrowth (storage test)"})

    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()

    assert extracted.signature is not None
    row = ResourceStorage.objects.get()
    assert row.id == extracted.id
    assert row.type == Tag(category="resource", value="djangostorageresourcemock")
    assert row.hash == str(extracted.signature.hash)
    assert row.config == {"user_agent": "DataGrowth (storage test)"}
    expected_signature = extracted.model_dump(mode="json")["signature"]
    # MySQL stores numbers in JSON that don't fit in 64 bits as floats, so the stored hash is rounded.
    # That rounding can differ from Python's float() in the last digit, so the hash only gets compared approximately.
    # The exact hash is in the hash column (see test_load_takes_hash_from_its_column).
    if connection.vendor == "mysql":
        assert row.signature["hash"] == pytest.approx(float(expected_signature["hash"]), rel=1e-12)
        expected_signature["hash"] = row.signature["hash"]
    assert row.signature == expected_signature
    assert "super-secret-token" not in str(row.signature)
    assert row.result == extracted.model_dump(mode="json")["result"]
    assert row.status == 200


@pytest.mark.django_db
def test_extract_close_skips_save_when_storage_disallows_it(resource: DjangoStorageResourceMock,
                                                            mocked_session: Mock, tmp_path: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    configure_storage(resource, root=tmp_path, allow_save=False)

    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()

    assert ResourceStorage.objects.exists() is False


@pytest.mark.django_db
def test_extract_uses_database_before_extractor(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                                tmp_path: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    configure_storage(resource, root=tmp_path)
    resource.config.update({"user_agent": "DataGrowth (storage test)"})

    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()

    mocked_session.send.reset_mock()
    cached = resource.extract("get", "books", slug="python", page="1")

    mocked_session.send.assert_not_called()
    assert isinstance(cached, DjangoStorageResourceMock)
    assert cached.id == extracted.id
    assert cached.signature is not None and extracted.signature is not None
    assert cached.signature.hash == extracted.signature.hash
    assert cached.result == extracted.result
    assert isinstance(cached.config, ConfigurationType)
    assert cached.config._namespace == ["resource_http_mock", "http_resource", "resource"]
    assert cached.config.user_agent == "DataGrowth (storage test)"


@pytest.mark.django_db
def test_load_takes_hash_from_its_column(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                         tmp_path: Path) -> None:
    """
    MySQL stores numbers in JSON that don't fit in 64 bits as floats, so it returns the signature hash rounded.
    This test saves a Resource, replaces the hash inside the stored signature with the float that MySQL would return,
    and asserts that loading still gives the exact hash, which DjangoStorage takes from the hash column of the row.
    """
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path)
    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()
    assert extracted.signature is not None
    row = ResourceStorage.objects.get()
    row.signature = {**row.signature, "hash": float(extracted.signature.hash)}
    row.save()

    loaded = storage.load(extracted.signature, load_as=DjangoStorageResourceMock)

    assert loaded is not None and loaded.signature is not None
    assert loaded.signature.hash == extracted.signature.hash


@pytest.mark.django_db
def test_extract_allow_load_may_skip_database(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                              tmp_path: Path) -> None:
    mocked_session.send.side_effect = [
        make_response(200, "{\"ok\": true}"),
        make_response(200, "{\"ok\": false}"),
    ]
    configure_storage(resource, root=tmp_path, allow_load=False)

    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()

    refreshed = resource.extract("get", "books", slug="python", page="1")

    assert mocked_session.send.call_count == 2
    assert refreshed.result is not None
    assert refreshed.result.body == "{\"ok\": false}"


@pytest.mark.django_db
def test_close_updates_existing_row(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                    tmp_path: Path) -> None:
    mocked_session.send.side_effect = [
        make_response(200, "{\"ok\": true}"),
        make_response(200, "{\"ok\": false}"),
    ]
    configure_storage(resource, root=tmp_path, allow_load=False)

    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()
    refreshed = resource.extract("get", "books", slug="python", page="1")
    refreshed.metadata["updated"] = True
    refreshed.close()

    row = ResourceStorage.objects.get()
    assert row.id == extracted.id
    assert row.metadata == {"updated": True}
    assert row.result is not None and row.result["body"] == "{\"ok\": false}"


@pytest.mark.django_db
def test_close_saves_binary_result(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                   tmp_path: Path) -> None:
    mocked_session.send.return_value = make_response(200, b"%PDF\xff\x00", {"content-type": "application/pdf"})
    configure_storage(resource, root=tmp_path)

    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()
    assert extracted.signature is not None

    cached = resource.extract("get", "books", slug="python", page="1")
    assert cached.result is not None
    assert cached.result.body_encoding == "base64"
    assert cached.result.get_body() == b"%PDF\xff\x00"


@pytest.mark.django_db
def test_close_saves_resource_without_result(resource: DjangoStorageResourceMock, tmp_path: Path) -> None:
    storage = configure_storage(resource, root=tmp_path)
    resource.signature = resource.prepare_extract("get", "books", slug="python", page="1")
    resource.close()

    loaded = storage.load(resource.signature, load_as=DjangoStorageResourceMock)
    assert isinstance(loaded, DjangoStorageResourceMock)
    assert loaded.id == resource.id
    assert loaded.result is None


@pytest.mark.django_db
def test_extract_close_saves_snapshot(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                      tmp_path: Path, media_root: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    configure_storage(resource, root=tmp_path, snapshots=True)

    extracted = resource.extract("get", "books", slug="python", page="1")
    extracted.close()

    assert ResourceStorage.objects.filter(id=extracted.id).exists() is True
    snapshot_path = get_directory(media_root, extracted) / "snapshot.txt"
    assert snapshot_path.read_text(encoding="utf-8") == "snapshot of the response"


@pytest.mark.django_db
def test_storage_save_and_load_respect_permissions(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                                   tmp_path: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path, allow_save=False, allow_load=False)

    extracted = resource.extract("get", "books", slug="python", page="1")
    assert extracted.signature is not None
    with pytest.raises(PermissionError, match="allow_save=false"):
        storage.save(extracted)
    with pytest.raises(PermissionError, match="allow_load=false"):
        storage.load(extracted.signature)


# ==============================
# files
# ==============================


@pytest.mark.django_db
def test_storage_write_and_read_use_default_storage(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                                    tmp_path: Path, media_root: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path)

    extracted = resource.extract("get", "books", slug="python", page="1")
    assert extracted.signature is not None
    name = storage.write(extracted.signature, "payload.txt", "hello world")

    expected_name = f"resources/djangostorageresourcemock/{extracted.signature.hash}/payload.txt"
    assert name == Path(expected_name)
    assert (media_root / expected_name).exists() is True
    assert storage.read(extracted.signature, "payload.txt") == "hello world"


@pytest.mark.django_db
def test_storage_write_overwrites_existing_file(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                                tmp_path: Path, media_root: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path)

    extracted = resource.extract("get", "books", slug="python", page="1")
    assert extracted.signature is not None
    first_name = storage.write(extracted.signature, "payload.txt", "first")
    second_name = storage.write(extracted.signature, "payload.txt", "second")

    assert first_name == second_name
    assert storage.read(extracted.signature, "payload.txt") == "second"
    assert sorted(path.name for path in get_directory(media_root, extracted).iterdir()) == ["payload.txt"]


@pytest.mark.django_db
def test_storage_write_uses_project_directory(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                              tmp_path: Path, media_root: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path, project=["project", "datagrowth"])

    extracted = resource.extract("get", "books", slug="python", page="1")
    assert extracted.signature is not None
    name = storage.write(extracted.signature, "payload.txt", "hello world")

    expected_name = f"project/datagrowth/resources/djangostorageresourcemock/{extracted.signature.hash}/payload.txt"
    assert name == Path(expected_name)
    assert (media_root / name).exists() is True


@pytest.mark.django_db
def test_storage_write_rejects_absolute_project_directory(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                                          tmp_path: Path, media_root: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path, project=["/", "project"])

    extracted = resource.extract("get", "books", slug="python", page="1")
    assert extracted.signature is not None
    with pytest.raises(ImproperlyConfigured, match="relative directories.project"):
        storage.write(extracted.signature, "payload.txt", "hello world")


@pytest.mark.django_db
def test_storage_write_and_read_use_tmp_directory(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                                  tmp_path: Path, media_root: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path)

    extracted = resource.extract("get", "books", slug="python", page="1")
    file_path = storage.write_tmp("tmp.bin", b"\xff\xfe")

    assert file_path == tmp_path / "tmp" / "tmp.bin"
    assert file_path.exists() is True
    assert storage.read_tmp("tmp.bin") == b"\xff\xfe"
    assert (get_directory(media_root, extracted) / "tmp.bin").exists() is False


@pytest.mark.django_db
def test_storage_read_as_bytes(resource: DjangoStorageResourceMock, mocked_session: Mock, tmp_path: Path,
                               media_root: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path)

    extracted = resource.extract("get", "books", slug="python", page="1")
    assert extracted.signature is not None
    # Binary data that happens to be valid UTF-8 would come back as str without as_bytes
    storage.write(extracted.signature, "blob.bin", b"%PDF")
    storage.write(extracted.signature, "binary.bin", b"\xff\xfe")
    storage.write_tmp("tmp.bin", b"%PDF")

    assert storage.read(extracted.signature, "blob.bin") == "%PDF"
    assert storage.read(extracted.signature, "blob.bin", as_bytes=True) == b"%PDF"
    assert storage.read(extracted.signature, "binary.bin") == b"\xff\xfe"
    assert storage.read_tmp("tmp.bin") == "%PDF"
    assert storage.read_tmp("tmp.bin", as_bytes=True) == b"%PDF"


@pytest.mark.django_db
@pytest.mark.parametrize("filename,message", [
    ("/absolute.txt", "relative path"),
    ("files/blob.bin", "Nested paths"),
    ("data.json", "reserved"),
])
def test_storage_rejects_invalid_filenames(resource: DjangoStorageResourceMock, mocked_session: Mock,
                                           tmp_path: Path, media_root: Path, filename: str, message: str) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    storage = configure_storage(resource, root=tmp_path)

    extracted = resource.extract("get", "books", slug="python", page="1")
    assert extracted.signature is not None
    with pytest.raises(ValueError, match=message):
        storage.write(extracted.signature, filename, "hello")
    with pytest.raises(ValueError, match=message):
        storage.read(extracted.signature, filename)
    with pytest.raises(ValueError, match=message):
        storage.write_tmp(filename, "hello")
    with pytest.raises(ValueError, match=message):
        storage.read_tmp(filename)


# ==============================
# deletion
# ==============================


@pytest.fixture
def stored_resources(mocked_session: Mock, tmp_path: Path,
                     media_root: Path) -> Iterator[list[DjangoStorageResourceMock]]:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    resource = make_resource(mocked_session)
    storage = configure_storage(resource, root=tmp_path)
    stored = []
    for page in ["1", "2"]:  # one instance gets a new id for each signature
        extracted = resource.extract("get", "books", slug="python", page=page)
        extracted.close()
        assert extracted.signature is not None
        storage.write(extracted.signature, "payload.txt", f"page {page}")
        stored.append(extracted.model_copy())
    yield stored


@pytest.mark.django_db
def test_delete_row_removes_its_files_after_commit(stored_resources: list[DjangoStorageResourceMock],
                                                   media_root: Path, django_capture_on_commit_callbacks: Any) -> None:
    deleted, kept = stored_resources

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        ResourceStorage.objects.get(id=deleted.id).delete()
    assert (get_directory(media_root, deleted) / "payload.txt").exists() is True  # before commit

    for callback in callbacks:
        callback()
    assert (get_directory(media_root, deleted) / "payload.txt").exists() is False
    assert (get_directory(media_root, kept) / "payload.txt").exists() is True


@pytest.mark.django_db
def test_queryset_delete_removes_files(stored_resources: list[DjangoStorageResourceMock], media_root: Path,
                                       django_capture_on_commit_callbacks: Any) -> None:
    with django_capture_on_commit_callbacks(execute=True):
        ResourceStorage.objects.all().delete()

    for stored in stored_resources:
        assert (get_directory(media_root, stored) / "payload.txt").exists() is False


# ==============================
# templates
# ==============================


@pytest.fixture
def template_directory(settings: Any, tmp_path: Path) -> Path:
    template_directory = tmp_path / "templates"
    template_directory.mkdir(parents=True, exist_ok=True)
    settings.TEMPLATES = [
        {
            "NAME": "django",
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "DIRS": [str(template_directory)],
        },
        {
            "NAME": "prompts",
            "BACKEND": "django.template.backends.jinja2.Jinja2",
            "DIRS": [str(template_directory)],
            "OPTIONS": {"autoescape": False},
        },
    ]
    return template_directory


def test_storage_render_template_uses_configured_engine(resource: DjangoStorageResourceMock, tmp_path: Path,
                                                        template_directory: Path) -> None:
    storage = configure_storage(resource, root=tmp_path)
    (template_directory / "greeting.txt").write_text("Hello {{ name }}", encoding="utf-8")

    assert storage.render_template("greeting.txt", {"name": "Tom & 'Jerry'"}) == "Hello Tom &amp; &#x27;Jerry&#x27;"
    storage.config.update({"template_engine": "prompts"})
    assert storage.render_template("greeting.txt", {"name": "Tom & 'Jerry'"}) == "Hello Tom & 'Jerry'"


def test_storage_render_template_raises_template_render_error(resource: DjangoStorageResourceMock, tmp_path: Path,
                                                              template_directory: Path) -> None:
    storage = configure_storage(resource, root=tmp_path)
    storage.config.update({"template_engine": "prompts"})
    (template_directory / "broken.txt").write_text("{% if %}", encoding="utf-8")

    with pytest.raises(DGTemplateRenderError, match="broken.txt"):
        storage.render_template("broken.txt", {})


def test_storage_render_template_raises_template_not_found(resource: DjangoStorageResourceMock, tmp_path: Path,
                                                           template_directory: Path) -> None:
    storage = configure_storage(resource, root=tmp_path)

    with pytest.raises(DGTemplateNotFound, match="missing.txt"):
        storage.render_template("missing.txt", {})
