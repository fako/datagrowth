from __future__ import annotations

from typing import Any, ClassVar, Literal, Type, Self, Generic, cast
from uuid import uuid4
from datetime import datetime, timedelta, timezone
import base64
from pathlib import Path
from pydantic import BaseModel, Field, PrivateAttr, UUID4, field_serializer, field_validator, model_validator

from datagrowth.exceptions import DGExtractionDisabled
from datagrowth.configuration import ConfigurationType
from datagrowth.registry import DATAGROWTH_REGISTRY, Tag
from datagrowth.signatures import DataBody, DataMode, DataPart, Signature, InputsValidator
from datagrowth.utils.data import get_media_type, is_text_media_type
from datagrowth.utils.encoding import decode_text_body, get_content_type_charset, looks_like_text
from datagrowth.resources.protocols import (ResourceExtractorProtocol, ResourceProtocol, ResourceSignatureType,
                                            ResourceStorageProtocol)


class Result(BaseModel):
    content_type: str
    head: dict[str, str] = Field(default_factory=dict)
    # The storage form of the body. Read it through get_body, which undoes the body_encoding.
    body: str | None = None  # read through get_body instead to undo encodings
    body_encoding: Literal["text", "base64"] = "text"
    errors: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    model_config = {
        "frozen": True
    }

    @classmethod
    def from_bytes(cls, content_type: str | None, head: dict[str, str], data: bytes | None) -> Result:
        """
        Creates a Result from a raw body.
        Text media types get decoded to str, see decode_text_body for how the charset gets determined.
        Everything else is binary and gets stored as base64, so that no byte gets lost.
        Bodies without a (known) media type are stored as text only when they are clean UTF-8 without NUL bytes.
        """
        content_type = content_type or "unknown/unknown"
        if data is None:
            return cls(content_type=content_type, head=head, body=None)
        media_type = get_media_type(content_type)
        is_text = is_text_media_type(media_type) or (media_type == "unknown/unknown" and looks_like_text(data))
        if is_text:
            return cls(content_type=content_type, head=head, body=decode_text_body(data, content_type))
        return cls(content_type=content_type, head=head, body=base64.b64encode(data).decode("ascii"),
                   body_encoding="base64")

    @property
    def media_type(self) -> str:
        return get_media_type(self.content_type)

    @property
    def charset(self) -> str | None:
        return get_content_type_charset(self.content_type)

    def get_body(self) -> str | bytes | None:
        """
        Returns the body as str for text and as bytes for binary content, or None when there is no body.
        Results stored before body_encoding existed load as text and return their str unchanged.
        """
        if self.body is None:
            return None
        if self.body_encoding == "base64":
            return base64.b64decode(self.body)
        return self.body

    @field_validator("created_at", mode="after")
    @classmethod
    def normalize_created_at(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Resource(BaseModel, Generic[ResourceSignatureType]):

    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="resource")
    STORAGE: ClassVar[Tag | None] = None
    EXTRACTOR: ClassVar[Tag | None] = None
    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = InputsValidator

    id: UUID4 = Field(default_factory=uuid4)
    type: Tag = Field(default_factory=lambda: Tag(category="resource", value="resource"))
    config: ConfigurationType = Field(default_factory=lambda: ConfigurationType(namespace=["global"]))
    signature: ResourceSignatureType | None = None
    result: Result | None = None

    status: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)
    purge_at: datetime | None = Field(default_factory=lambda: datetime.now(timezone.utc) + timedelta(days=30))

    @property
    def storage(self) -> ResourceStorageProtocol | None:
        return self._storage

    @property
    def extractor(self) -> ResourceExtractorProtocol[ResourceSignatureType] | None:
        return self._extractor

    #####################
    # Public interface
    #####################

    @classmethod
    def get_name(cls) -> str:
        return cls.__name__

    def prepare_extract(self, *args: Any, **kwargs: Any) -> ResourceSignatureType:
        """
        Takes arbitrary input data and performs the validation and transformation necessary to execute data extraction.
        By default uses INPUTS_VALIDATOR of type InputsValidator, which delegates validation to Pydantic.
        """
        inputs = self.INPUTS_VALIDATOR.from_inputs(*args, **kwargs)
        return self.prepare_inputs(inputs)

    def extract(self, *args: Any, **kwargs: Any) -> Self:
        # Validate the inputs to arrive at a Signature used for extraction
        if self.signature is None or args or kwargs:
            signature = self.prepare_extract(*args, **kwargs)
        else:
            signature = self.signature

        # Try to look up the Signature in storage
        if self.storage is not None:
            # Downgrade Signature to basic format and check against storage if extraction has taken place already
            if self.storage.config.allow_load:
                storage_signature = Signature(**signature.model_dump(mode="json"))
                loaded_resource = self.storage.load(storage_signature, load_as=self.__class__)
                if loaded_resource is not None:
                    if isinstance(loaded_resource, self.__class__):
                        return cast(Self, loaded_resource)
                    if isinstance(loaded_resource, Resource):
                        # Storage can deserialize to a generic Resource; here we cast back to the active subclass.
                        loaded_data = loaded_resource.model_dump(mode="python")
                        loaded_data["signature"] = signature
                        subclass_resource = self.__class__.model_validate(loaded_data)
                        return cast(Self, subclass_resource)

        # Save extraction progress on the Resource
        # A Resource identifies one signature: switching to another signature makes it a new Resource
        if self.signature is not None and self.signature.hash != signature.hash:
            self.id = uuid4()
        self.signature = signature

        # Validate that extraction is actually allowed/possible
        if self.extractor is None:
            raise DGExtractionDisabled(
                f"{self.__class__.__name__} does not specify an extractor or implement the extract method.",
                resource=self
            )

        # Attempt extracting data from the remote as prescribed by prepare_signature method
        self.open_signature(signature)
        raw_extracted = self.extractor.extract(signature)
        extracted = cast("Resource[ResourceSignatureType]", raw_extracted)
        if isinstance(extracted, self.__class__):
            extracted.handle_errors()
            return cast(Self, extracted)
        self.update(extracted)
        self.handle_errors()
        return self

    def update(self, other: ResourceProtocol) -> None:
        if not isinstance(other, Resource):
            raise TypeError(f"Expected a Resource as input to update with, got {other.__class__.__name__}.")
        self.signature = cast(ResourceSignatureType | None, other.signature)
        self.result = other.result
        self.status = other.status
        self.metadata = dict(other.metadata)

    def close(self) -> Self:
        if self.storage is not None and self.storage.config.allow_save and self.signature is not None:
            self.storage.save(self)
            if self.storage.config.snapshots:
                self.close_snapshot(self.storage)
        if self.signature is not None:
            self.signature.close()
        return self

    @staticmethod
    def _resolve_locator(locator: str, encoding: str = "utf-8") -> bytes:
        if locator.startswith("file://"):
            return Path(locator.removeprefix("file://")).read_bytes()
        if locator.startswith("http://") or locator.startswith("https://"):
            return locator.encode(encoding)
        return base64.b64decode(locator.encode("ascii"))

    def open_signature(self, signature: ResourceSignatureType) -> None:
        if signature.mode == DataMode.DATA:
            data = signature.data
            if not isinstance(data, DataBody):
                raise TypeError("DATA mode signature.data must be a DataBody.")
            signature.set_data_bytes(self._resolve_locator(data.content, data.encoding or "utf-8"))
        elif signature.mode == DataMode.MULTIPART:
            raw_parts = signature.data
            if not isinstance(raw_parts, list):
                raise TypeError("MULTIPART mode signature.data must be a list.")
            resolved_parts: list[dict[str, Any]] = []
            for part in raw_parts:
                if not isinstance(part, DataPart):
                    raise TypeError("Each MULTIPART part must be a DataPart.")
                if part.content_type is not None:
                    resolved = part.model_dump()
                    resolved["content"] = self._resolve_locator(part.content, part.encoding or "utf-8")
                    resolved_parts.append(resolved)
                else:
                    resolved_parts.append(part.model_dump())
            signature.set_data_parts(resolved_parts)

    def next(self) -> Self | None:
        return None

    @property
    def success(self) -> bool:
        raise NotImplementedError

    @property
    def content(self) -> tuple[str | None, Any]:
        if self.result is None:
            return None, None
        data = self.result.get_body() if self.success else self.result.errors
        return self.result.media_type, data

    def prepare_inputs(self, inputs: InputsValidator) -> ResourceSignatureType:
        raise NotImplementedError

    def handle_errors(self) -> None:
        return None

    def close_snapshot(self, storage: ResourceStorageProtocol) -> None:
        return None

    #####################
    # Pydantic plumbing
    #####################

    model_config = {
        "arbitrary_types_allowed": True
    }

    _storage: ResourceStorageProtocol | None = PrivateAttr(default=None)
    _extractor: ResourceExtractorProtocol[ResourceSignatureType] | None = PrivateAttr(default=None)

    def model_post_init(self, __context: Any) -> None:
        cls = self.__class__
        self._storage = DATAGROWTH_REGISTRY.get_storage(cls.STORAGE) if cls.STORAGE else None
        self._extractor = DATAGROWTH_REGISTRY.get_extractor(cls.EXTRACTOR) if cls.EXTRACTOR else None

    @classmethod
    def _get_config_namespaces(cls) -> list[str]:
        namespaces: list[str] = []
        for klass in cls.mro():
            namespace = klass.__dict__.get("NAMESPACE")
            if namespace is None:
                continue
            namespace_tags = [namespace] if isinstance(namespace, Tag) else list(namespace)
            for tag in namespace_tags:
                namespaces.append(tag.value)
        return namespaces or ["global"]

    @model_validator(mode="before")
    @classmethod
    def normalize_config(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        data = dict(data)
        raw_config = data.get("config")
        if raw_config is None:
            data["config"] = ConfigurationType(namespace=cls._get_config_namespaces())
        elif isinstance(raw_config, dict):
            config = ConfigurationType(namespace=cls._get_config_namespaces())
            config.update(raw_config)
            data["config"] = config
        elif not isinstance(raw_config, ConfigurationType):
            raise TypeError(
                f"Resource config expects a dict, ConfigurationType or None. Got {type(raw_config)}"
            )
        return data

    @model_validator(mode="before")
    @classmethod
    def prefill_type(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        raw_type = data.get("type")
        if isinstance(raw_type, Tag):
            if raw_type.category != "resource":
                raise ValueError(f"Resource type expects a Tag with the resource category not '{raw_type.category}'.")
        else:
            data["type"] = Tag(category="resource", value=cls.get_name().lower())
        return data

    @field_serializer("config")
    def serialize_config(self, config: ConfigurationType | None, info: Any) -> dict[str, Any] | None:
        if config is None:
            return None
        context = info.context or {}
        protected = bool(context.get("config_protected", False))
        private = bool(context.get("config_private", False))
        return config.to_dict(protected=protected, private=private)

    def _equality_key(self) -> tuple:
        # Include type if it matters for identity
        if self.signature is not None:
            return "sig", self.type, self.signature.hash
        return "id", self.type, self.id

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Resource):
            return NotImplemented
        return self._equality_key() == other._equality_key()

    def __hash__(self) -> int:
        return hash(self._equality_key())


__all__ = [
    "Result",
    "Resource",
]
