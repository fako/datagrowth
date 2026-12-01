# This package gets imported while Django loads apps (for instance through the extractors module).
# Defining models at that moment raises AppRegistryNotReady, so exports load lazily.
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from datagrowth.django.resources.http import DjangoHttpResource
    from datagrowth.django.resources.models import ResourceStorageModel


__all__ = [
    "DjangoHttpResource",
    "ResourceStorageModel",
]


def __getattr__(name: str) -> Any:
    if name == "ResourceStorageModel":
        from datagrowth.django.resources.models import ResourceStorageModel
        return ResourceStorageModel

    if name == "DjangoHttpResource":
        from datagrowth.django.resources.http import DjangoHttpResource
        return DjangoHttpResource

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
