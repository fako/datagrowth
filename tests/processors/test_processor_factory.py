from collections.abc import Iterator

import pytest

from datagrowth.registry import DATAGROWTH_REGISTRY
from datagrowth.processors.base import Processor, ProcessorFactory
from datagrowth.processors.input.transform import TransformProcessor


OBJECTIVE = {"@": "$.records", "id": "$.id"}


@pytest.fixture
def registered_transform_processor() -> Iterator[None]:
    DATAGROWTH_REGISTRY.register_processor("processor:TransformProcessor", TransformProcessor)
    yield
    DATAGROWTH_REGISTRY.unregister_processor("processor:TransformProcessor")


def test_factory_with_class() -> None:
    factory = ProcessorFactory(TransformProcessor, defaults={"objective": OBJECTIVE}, method="transform")
    processor, method = factory.build_with_callable()
    assert isinstance(processor, TransformProcessor)
    assert method == processor.transform
    assert list(processor.transform("application/json", {"records": [{"id": 1}]})) == [{"id": 1}]


def test_factory_with_registered_name(registered_transform_processor: None) -> None:
    factory = ProcessorFactory("TransformProcessor.transform", defaults={"objective": OBJECTIVE})
    processor, method = factory.build_with_callable()
    assert isinstance(processor, TransformProcessor)
    assert method == processor.transform
    assert list(processor.transform("application/json", {"records": [{"id": 1}]})) == [{"id": 1}]
    assert isinstance(Processor.create_processor("TransformProcessor", {}), TransformProcessor)


def test_factory_with_unregistered_name() -> None:
    factory = ProcessorFactory("TransformProcessor.transform")  # creating the factory doesn't need registration
    with pytest.raises(ValueError, match="Could not find a processor named 'TransformProcessor'"):
        factory.build()
