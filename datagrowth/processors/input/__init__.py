# Seeding and iterators depend on Django models, so they load lazily.
# That way TransformProcessor can be imported without Django.
from typing import TYPE_CHECKING, Any

from datagrowth.processors.input.transform import TransformProcessor
from datagrowth.processors.input.extraction import ExtractProcessor  # deprecated, use TransformProcessor instead

if TYPE_CHECKING:
    from datagrowth.processors.input.iterators import content_iterator
    from datagrowth.processors.input.seeding import HttpSeedingProcessor, SeedingProcessorFactory


__all__ = [
    "TransformProcessor",
    "ExtractProcessor",
    "content_iterator",
    "HttpSeedingProcessor",
    "SeedingProcessorFactory",
]


def __getattr__(name: str) -> Any:
    if name == "content_iterator":
        from datagrowth.processors.input.iterators import content_iterator as _content_iterator
        return _content_iterator

    if name in {"HttpSeedingProcessor", "SeedingProcessorFactory"}:
        from datagrowth.processors.input.seeding import (
            HttpSeedingProcessor as _HttpSeedingProcessor,
            SeedingProcessorFactory as _SeedingProcessorFactory,
        )
        return {
            "HttpSeedingProcessor": _HttpSeedingProcessor,
            "SeedingProcessorFactory": _SeedingProcessorFactory,
        }[name]

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
