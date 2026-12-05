from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from datagrowth.registry import DATAGROWTH_REGISTRY
from datagrowth.configuration import ConfigurationProperty, ConfigurationType
from datagrowth.protocols import ProcessorProtocol


class Processor:
    """
    This class is the base class for all processors.
    All processors have a config attribute that contains the configuration for the ``Processor``.

    For the rest the base class mainly provides the ``create_processor`` and ``get_processor_class`` class methods.
    Any class inheriting from ``Processor`` can be loaded through these methods by its name.
    This is useful when you want to transfer the ``Processor`` without transferring the actual callables,
    because most transportation formats (like JSON) don't support callables.
    """

    config: ConfigurationProperty = ConfigurationProperty()

    def __init__(self, config: ConfigurationType | dict[str, Any]) -> None:
        assert isinstance(config, (dict, ConfigurationType)), "Processor expects to get a configuration."
        self.config = config

    @staticmethod
    def get_processor_components(processor_definition: str) -> tuple[str, str]:
        try:
            processor_name, method_name = processor_definition.split(".")
            return processor_name, method_name
        except ValueError:
            raise AssertionError(
                "Processor definition should be a dotted string "
                "in the form of 'class.method' got '{}' instead".format(processor_definition)
            )

    @staticmethod
    def create_processor(processor_name: str, config: ConfigurationType | dict[str, Any]) -> "ProcessorProtocol":
        """
        This method will load the Processor class given by name and instantiate it with the given configuration.
        """
        processor_class = Processor.get_processor_class(processor_name)
        if processor_class is None:
            raise AssertionError(
                "Could not import a processor named {} from any processors module.".format(processor_name)
            )
        return processor_class(config=config)

    @staticmethod
    def get_processor_class(processor_name: str) -> type["ProcessorProtocol"] | None:
        """
        This method will load the Processor class given by name and return it.
        If the Processor does not exist in an installed app it will return None instead
        """
        try:
            return DATAGROWTH_REGISTRY.get_class(f"processor:{processor_name}")
        except KeyError:
            return None


class ProcessorFactory:
    """
    Builds processors from a ``Processor`` class or from a "Processor.method" name.

    A name gets resolved through the registry the first time the processor class is needed.
    That way a factory can get created before processors are registered, for instance as a class attribute.
    """

    def __init__(self, processor: type[Processor] | str, defaults: dict[str, Any] | None = None,
                 method: str | None = None) -> None:
        self.defaults: dict[str, Any] = defaults or {}
        self._processor: type[ProcessorProtocol] | None = None
        self._processor_name: str | None = None
        if isinstance(processor, str):
            processor_name, method_name = Processor.get_processor_components(processor)
            self._processor_name = processor_name
            self.method: str | None = method_name
        elif inspect.isclass(processor) and issubclass(processor, Processor):
            self._processor = processor
            self.method = method
        else:
            raise TypeError("Expected a Processor or name and method of a Processor to build")

    @property
    def processor(self) -> type[ProcessorProtocol]:
        if self._processor is None:
            processor_class = Processor.get_processor_class(str(self._processor_name))
            if processor_class is None:
                raise ValueError(
                    f"Could not find a processor named '{self._processor_name}'. "
                    f"Processors can only be found by name after they got registered."
                )
            self._processor = processor_class
        return self._processor

    def build(self, config: ConfigurationType | dict[str, Any] | None = None,
              **kwargs: Any) -> "ProcessorProtocol":
        config = config or {}
        if isinstance(config, ConfigurationType):
            config.supplement(self.defaults)
        else:
            config.update(self.defaults)
        return self.processor(config)

    def build_with_callable(self, config: ConfigurationType | dict[str, Any] | None = None,
                            asynchronous: bool = False,
                            **kwargs: Any) -> tuple["ProcessorProtocol", Callable[..., Any] | "ProcessorProtocol"]:
        prc = self.build(config=config, **kwargs)
        clb = getattr(prc, self.method) if self.method else prc
        if asynchronous:
            clb = getattr(clb, "delay")
        return prc, clb
