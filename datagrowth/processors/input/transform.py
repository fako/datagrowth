from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from copy import copy
from types import GeneratorType
from typing import Any, Protocol

from datagrowth.configuration import ConfigurationProperty, ConfigurationType
from datagrowth.exceptions import DGNoContent
from datagrowth.processors.base import Processor
from datagrowth.utils.data import reach, is_json_media_type


ObjectiveValue = str | Callable[..., Any]


class ContentSource(Protocol):
    """
    Anything with a content property, which is what a ``Resource`` provides.
    """

    @property
    def content(self) -> tuple[str | None, Any]:
        ...


class TransformProcessor(Processor):
    """
    The ``TransformProcessor`` takes an objective through its configuration.
    Using this objective it will extract a list of objects from the input data possibly transforming it.

    Objectives are dictionaries that require at least an "@" key and one other item.
    Values in this dictionary can be one of the following:

     * A JSON path as described by the reach function (for JSON extraction)
     * A string containing BeautifulSoup expressions using the "soup" and "el" variables
       (for HTML/XML extraction, not recommended)
     * A callable that takes a soup and el argument (for HTML/XML extraction, recommended)
       or a node argument (for JSON extraction)

    These values will be called/parsed to extract data from the input data.
    The extracted data gets stored under the keys.

    The special "@" key indicates where extraction should start and its value should result in a list or generator.
    By default objective values get evaluated against elements in the list retrieved from the '@' value.
    Objective items who's keys start with "#" will get evaluated against the entire input.

    The output of the ``TransformProcessor`` will typically consist of a list of objects.
    Each object shares the same keys as the objective except the "@" key.
    Any keys in the objective that start with "#" will have the same value for all extracted objects,
    but the "#" will get stripped from the object keys.
    """

    config = ConfigurationProperty(
        storage_attribute="_config",
        defaults=None,  # This will now lookup defaults at package level. Use register_defaults to set defaults.
        private=["_objective"],
        namespace="transform_processor"
    )

    def __init__(self, config: ConfigurationType | dict[str, Any]) -> None:
        super().__init__(config)
        self._at: ObjectiveValue | None = None
        self._context: dict[str, ObjectiveValue] = {}
        self._objective: dict[str, ObjectiveValue] = {}
        if "_objective" in config or "objective" in config:
            self.load_objective(self.config.objective)

    def load_objective(self, objective: dict[str, ObjectiveValue]) -> None:
        """
        Normally an objective is passed to the ``TransformProcessor`` through its configuration.
        Use this method to load an objective after the ``TransformProcessor`` got initialized.

        :param objective: the objective to use for transformation
        """
        assert isinstance(objective, dict), "An objective should be a dict."
        for key, value in objective.items():
            if key == "@":
                self._at = value
            elif key.startswith("#"):
                self._context.update({key[1:]: value})
            else:
                self._objective.update({key: value})
        assert self._objective or self._context, "No objectives loaded from objective {}".format(objective)
        if self._objective:
            assert self._at, \
                "TransformProcessor did not load elements to start with from its objective {}. " \
                "Make sure that '@' is specified".format(objective)

    def pass_resource_through(self, resource: ContentSource) -> Any:
        """
        Sometimes you want to retrieve data as-is without filtering and/or transforming.
        This method is a convenience method to do just that for any ``Resource``.
        It's interface is similar to ``transform_resource`` in that you can just pass it a ``Resource``
        and it will return the data from that ``Resource``.

        :param resource: any resource
        :return: the data returned by the resource
        """
        media_type, data = resource.content
        return data

    def extract_from_resource(self, resource: ContentSource) -> Iterator[dict[str, Any]] | list[dict[str, Any]]:
        """
        Deprecated alias for ``transform_resource``.
        """
        return self.transform_resource(resource)

    def transform_resource(self, resource: ContentSource) -> Iterator[dict[str, Any]] | list[dict[str, Any]]:
        """
        This is the most common way to transform data with this class.
        It takes a ``Resource`` (which is a source of data) and tries to transform it immediately.

        :param resource: any resource
        :return: transformed objects from the Resource data
        """
        return self.transform(*resource.content)

    def extract(self, content_type: str | None, data: Any) -> Iterator[dict[str, Any]] | list[dict[str, Any]]:
        """
        Deprecated alias for ``transform``.
        """
        return self.transform(content_type, data)

    def transform(self, content_type: str | None, data: Any) -> Iterator[dict[str, Any]] | list[dict[str, Any]]:
        """
        Call this method to start transforming from the input data based on the objective.

        If your content_type is not supported by the transformer you could inherit from this class
        and write your own method.
        A content type of application/pdf would try to call an ``application_pdf`` method on this class
        passing it the data as an argument.
        The objective will be available as ``self.config.objective`` on the instance.

        :param content_type: The content type of the input data
        :param data: The input data to transform
        :return: transformed objects
        """
        assert self.config.objective, \
            "TransformProcessor.transform expects an objective to transform in the configuration."
        if content_type is None:
            return []
        if is_json_media_type(content_type):
            content_type = "application/json"
        content_type_method = content_type.replace("/", "_")
        method = getattr(self, content_type_method, None)
        if method is not None:
            return method(data)
        else:
            raise TypeError(f"Transform processor does not support content_type {content_type}")

    @staticmethod
    def _reach_objective(objective: ObjectiveValue | None, data: Any) -> Any:
        return objective(data) if callable(objective) else reach(objective, data)

    def application_json(self, data: Any) -> Iterator[dict[str, Any]]:
        context = {}
        for name, objective in self._context.items():
            context[name] = self._reach_objective(objective, data)

        nodes = self._reach_objective(self._at, data)
        if isinstance(nodes, dict) and self.config.extract_from_object_values:
            nodes = nodes.values()
        elif nodes is None:
            raise DGNoContent("Found no nodes at {}".format(self._at))
        elif not isinstance(nodes, (list, GeneratorType,)):
            nodes = [nodes]

        for node in nodes:
            result = copy(context)
            for name, objective in self._objective.items():
                result[name] = self._reach_objective(objective, node)
            yield result

    @staticmethod
    def _eval_extraction(name: str, objective: ObjectiveValue | None, soup: Any, el: Any = None) -> Any:
        if callable(objective):
            return objective(soup) if el is None else objective(soup, el)
        try:
            return eval(objective) if objective else None
        except Exception as exc:
            raise ValueError("Can't extract '{}'".format(name)) from exc

    def _extract_soup(self, soup: Any) -> Iterator[dict[str, Any]]:  # soup used in eval!

        context = {}
        for name, objective in self._context.items():
            context[name] = self._eval_extraction(name, objective, soup)

        at = self._eval_extraction("@", self._at, soup)
        elements: Iterable[Any]
        if self._at is None:  # objectives with only context keys yield a single result with that context
            elements = [None]
        elif at is None:
            raise DGNoContent("Found no elements at {}".format(self._at))
        elif isinstance(at, (list, GeneratorType,)):
            elements = at
        else:
            elements = [at]

        for el in elements:  # el used in eval!
            result = copy(context)
            for name, objective in self._objective.items():
                if not objective:
                    continue
                result[name] = self._eval_extraction(name, objective, soup, el)
            yield result

    def text_html(self, soup: Any) -> Iterator[dict[str, Any]]:
        for result in self._extract_soup(soup):
            yield result

    def text_xml(self, soup: Any) -> Iterator[dict[str, Any]]:
        for result in self._extract_soup(soup):
            yield result

    def application_xml(self, soup: Any) -> Iterator[dict[str, Any]]:
        for result in self._extract_soup(soup):
            yield result
