from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any, cast

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.template import TemplateDoesNotExist, TemplateSyntaxError
from django.template.loader import get_template
from jinja2 import TemplateError

from datagrowth.configuration import ConfigurationProperty, ConfigurationType
from datagrowth.exceptions import DGTemplateNotFound, DGTemplateRenderError
from datagrowth.registry import DATAGROWTH_REGISTRY, Tag
from datagrowth.signatures import Signature
from datagrowth.resources.protocols import ResourceProtocol
from datagrowth.resources.pydantic import Resource
from datagrowth.django.resources.models import ResourceStorageModel


class DjangoStorage:
    """
    Stores Resources as rows of a project defined ``ResourceStorageModel``.
    Which model stores which Resource type gets decided by the ``DGRESOURCES`` of the models.
    Files of a Resource go into Django's default storage, which is the media folder by default.
    Tmp files stay on local disk in ``directories.tmp``.

    Templates render through the template engines in Django's ``TEMPLATES`` setting.
    Both of Django's template backends autoescape HTML by default,
    which turns characters like ' and & into HTML entities.
    That breaks prompts, so configure a template engine with ``"OPTIONS": {"autoescape": False}``
    and select it by name with the ``storage.template_engine`` configuration.
    """

    tag = Tag(category="storage", value="django")
    config = ConfigurationProperty(namespace="storage")

    def __init__(self, config: ConfigurationType,
                 models: dict[Tag, type[ResourceStorageModel]] | None = None) -> None:
        self.config = config
        self._models = models

    #####################
    # Models
    #####################

    @property
    def models(self) -> dict[Tag, type[ResourceStorageModel]]:
        # Models are resolved on first use, because Resources may get created before Django apps are ready.
        if self._models is None:
            labels = self.config.get("models", None) or {}
            self._models = {
                Tag.from_string(tag): cast(type[ResourceStorageModel], apps.get_model(label))
                for tag, label in labels.items()
            }
        return self._models

    def get_model(self, tag: Tag) -> type[ResourceStorageModel]:
        try:
            return self.models[tag]
        except KeyError:
            raise ImproperlyConfigured(f"No ResourceStorageModel lists {tag} in DGRESOURCES")

    @staticmethod
    def _get_resource_tag(signature: Signature) -> Tag:
        if not signature.type:
            raise ValueError("DjangoStorage needs a Signature with a type to find the ResourceStorageModel.")
        return Tag(category="resource", value=signature.type)

    def save(self, resource: ResourceProtocol) -> Signature:
        if not self.config.allow_save:
            raise PermissionError("Saving resources is disabled by storage config (allow_save=false).")
        if resource.signature is None:
            raise ValueError("Can't save resource without a signature.")
        assert isinstance(resource, Resource), "DjangoStorage only supports Pydantic-based resources."

        model = self.get_model(resource.type)
        data = resource.model_dump(mode="json")
        fields = {
            "config": data["config"],
            "signature": data["signature"],
            "result": data["result"],
            "status": resource.status,
            "metadata": data["metadata"],
            "purge_at": resource.purge_at,
        }
        model.objects.update_or_create(
            type=resource.type,
            hash=str(resource.signature.hash),
            defaults=fields,
            create_defaults={"id": resource.id, **fields}
        )
        return resource.signature

    def load(self, signature: Signature, load_as: type[ResourceProtocol] | None = None) -> ResourceProtocol | None:
        if not self.config.allow_load:
            raise PermissionError("Loading resources is disabled by storage config (allow_load=false).")

        tag = self._get_resource_tag(signature)
        model = self.get_model(tag)
        row = model.objects.filter(type=tag, hash=str(signature.hash)).first()
        if row is None:
            return None
        load_cls = load_as or Resource[Signature]
        assert issubclass(load_cls, Resource), "DjangoStorage only supports Pydantic-based resources."
        loaded = load_cls.model_validate({
            "id": row.id,
            "type": row.type,
            "config": row.config,
            "signature": {**row.signature, "hash": row.hash},
            "result": row.result,
            "status": row.status,
            "metadata": row.metadata,
            "purge_at": row.purge_at,
        })
        return cast(ResourceProtocol, loaded)

    #####################
    # Files
    #####################

    def _get_project_prefix(self) -> list[str]:
        raw_directories = self.config.get("directories", {})
        if not isinstance(raw_directories, dict):
            raise TypeError("Storage directories configuration should be a dictionary.")
        value = raw_directories.get("project")
        if value is None:
            return []
        if isinstance(value, (str, Path)):
            parts = [str(value)]
        elif isinstance(value, (list, tuple)):
            parts = [str(part) for part in value]
        else:
            raise TypeError(f"Unsupported directory configuration type for 'project': {type(value)}")
        if parts and parts[0].startswith("/"):
            raise ImproperlyConfigured(
                "DjangoStorage expects a relative directories.project, because it prefixes names in Django storage."
            )
        return parts

    def get_directory_name(self, app_label: str, resource_type: str, signature_hash: int | str) -> str:
        """
        Returns the name of the directory in Django's default storage that holds the files of a stored Resource.
        """
        return "/".join([*self._get_project_prefix(), app_label, resource_type, str(signature_hash)])

    def _get_storage_name(self, signature: Signature, filename: str) -> str:
        tag = self._get_resource_tag(signature)
        model = self.get_model(tag)
        directory = self.get_directory_name(model._meta.app_label, tag.value, signature.hash)
        return f"{directory}/{filename}"

    @staticmethod
    def _validate_filename(filename: str, location: str) -> str:
        filename_path = Path(filename)
        if filename_path.is_absolute():
            raise ValueError(f"Filename must be a relative path in the {location} directory.")
        if filename_path.name != str(filename_path):
            raise ValueError(f"Nested paths are not allowed in the {location} directory.")
        if filename_path.name == "data.json":
            raise ValueError("Filename 'data.json' is reserved for storage.save() and storage.load().")
        return filename_path.name

    @staticmethod
    def _decode(data: bytes, as_bytes: bool) -> bytes | str:
        if as_bytes:
            return data
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data

    def read(self, signature: Signature, filename: str, *, as_bytes: bool = False) -> bytes | str:
        """
        Reads a file of the Resource with this signature from Django's default storage.
        Returns str when the file decodes as UTF-8 and bytes otherwise, unless as_bytes is True,
        which always returns the bytes as stored. Use as_bytes for binary files like snapshots of PDFs.
        """
        if not self.config.allow_read:
            raise PermissionError("Reading files is disabled by storage config (allow_read=false).")
        filename = self._validate_filename(filename, "signature")
        with default_storage.open(self._get_storage_name(signature, filename), "rb") as file:
            data = file.read()
        return self._decode(data, as_bytes)

    def write(self, signature: Signature, filename: str, data: bytes | str) -> Path:
        """
        Writes a file of the Resource with this signature to Django's default storage.
        Returns the name inside the storage, which is not a local path.
        """
        if not self.config.allow_write:
            raise PermissionError("Writing files is disabled by storage config (allow_write=false).")
        filename = self._validate_filename(filename, "signature")
        name = self._get_storage_name(signature, filename)
        # Storage.save renames files when the name exists, so existing files get deleted to overwrite them.
        if default_storage.exists(name):
            default_storage.delete(name)
        content = data.encode("utf-8") if isinstance(data, str) else data
        return Path(default_storage.save(name, ContentFile(content)))

    def _resolve_tmp_directory(self) -> Path:
        raw_directories = self.config.get("directories", {})
        if not isinstance(raw_directories, dict):
            raise TypeError("Storage directories configuration should be a dictionary.")
        value = raw_directories.get("tmp")
        if value is None:
            return Path.cwd()
        if isinstance(value, (str, Path)):
            directory = Path(value)
        elif isinstance(value, (list, tuple)):
            if not value:
                return Path.cwd()
            parts = [str(part) for part in value]
            directory = Path("/", *parts[1:]) if parts[0] == "/" else Path(*parts)
        else:
            raise TypeError(f"Unsupported directory configuration type for 'tmp': {type(value)}")
        return directory if directory.is_absolute() else (Path.cwd() / directory)

    def read_tmp(self, filename: str, *, as_bytes: bool = False) -> bytes | str:
        """
        Reads a file from the tmp directory on local disk. See read for how as_bytes affects the return type.
        """
        if not self.config.allow_read:
            raise PermissionError("Reading files is disabled by storage config (allow_read=false).")
        filename = self._validate_filename(filename, "tmp")
        return self._decode((self._resolve_tmp_directory() / filename).read_bytes(), as_bytes)

    def write_tmp(self, filename: str, data: bytes | str) -> Path:
        """
        Writes a file to the tmp directory on local disk and returns its local path.
        """
        if not self.config.allow_write:
            raise PermissionError("Writing files is disabled by storage config (allow_write=false).")
        filename = self._validate_filename(filename, "tmp")
        path = self._resolve_tmp_directory() / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_bytes(data)
        return path

    #####################
    # Templates
    #####################

    def render_template(self, template: str, context: dict[str, Any]) -> str:
        """
        Renders a template through Django's template engines.
        Uses the engine named by storage.template_engine or searches all engines when that is None.

        Django's template backends autoescape HTML by default. Prompts need an engine without autoescaping:
        ``"OPTIONS": {"autoescape": False}``.
        """
        engine = self.config.get("template_engine", None)
        try:
            return get_template(template, using=engine).render(context)
        except TemplateDoesNotExist as error:
            raise DGTemplateNotFound(
                f"Template '{template}' was not found by Django template engines.",
                template
            ) from error
        except (TemplateSyntaxError, TemplateError) as error:
            raise DGTemplateRenderError(
                f"Error rendering template '{template}': {error}",
                template
            ) from error


#####################
# Registration
#####################


def get_storage_models(candidates: Iterable[type[models.Model]]) -> dict[Tag, type[ResourceStorageModel]]:
    """
    Builds the mapping from Resource type tags to the ResourceStorageModel that stores them,
    out of the DGRESOURCES of concrete ResourceStorageModel classes.
    """
    storage_models: dict[Tag, type[ResourceStorageModel]] = {}
    for model in candidates:
        if not issubclass(model, ResourceStorageModel) or model._meta.abstract or model._meta.proxy:
            continue
        for tag in model.DGRESOURCES or []:
            if tag in storage_models:
                raise ImproperlyConfigured(
                    f"{tag} is listed in DGRESOURCES of both {storage_models[tag]._meta.label} "
                    f"and {model._meta.label}"
                )
            storage_models[tag] = model
    return storage_models


def delete_resource_files(sender: type[ResourceStorageModel], instance: ResourceStorageModel,
                          using: str | None = None, **kwargs: Any) -> None:
    """
    Deletes the files of a deleted storage row from Django's default storage, once the transaction commits.
    """
    storage = cast(DjangoStorage, DATAGROWTH_REGISTRY.get_storage(DjangoStorage.tag))
    directory = storage.get_directory_name(sender._meta.app_label, instance.type.value, instance.hash)

    def delete_files() -> None:
        try:
            _, filenames = default_storage.listdir(directory)
        except FileNotFoundError:
            return
        for filename in filenames:
            default_storage.delete(f"{directory}/{filename}")

    transaction.on_commit(delete_files, using=using)


def register_storage_models() -> dict[Tag, type[ResourceStorageModel]]:
    """
    Registers DjangoStorage with the mapping of all installed ResourceStorageModels,
    and makes sure that deleting their rows also deletes their files.
    Call this when Django apps are ready. Calling it again replaces the previous registration.
    """
    candidates = apps.get_models()
    storage_models = get_storage_models(candidates)
    DATAGROWTH_REGISTRY.register_storage(DjangoStorage.tag, DjangoStorage, config={
        "models": {str(tag): model._meta.label for tag, model in storage_models.items()}
    })
    for model in candidates:
        if not issubclass(model, ResourceStorageModel) or model._meta.abstract or model._meta.proxy:
            continue
        post_delete.connect(delete_resource_files, sender=model,
                            dispatch_uid=f"datagrowth_delete_resource_files_{model._meta.label_lower}")
    return storage_models
