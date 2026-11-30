import json
from typing import Any, ClassVar, Type

from string import Formatter
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from bs4 import BeautifulSoup
from pydantic import Field, HttpUrl

from datagrowth.exceptions import DGHttpError50X, DGHttpError40X
from datagrowth.registry import Tag
from datagrowth.signatures import DataBody, DataMode, DataPart, InputsSecurityLevel, InputsValidator
from datagrowth.resources.http.signature import HttpAuth, HttpSignature, HttpMethod
from datagrowth.resources.pydantic import Resource
from datagrowth.utils.data import is_json_media_type, is_ndjson_media_type, loads_ndjson


class HttpInputsValidator(InputsValidator):
    POSITIONAL_NAMES = ("method",)
    method: HttpMethod | None = Field(default=None)


class HttpResource(Resource[HttpSignature]):

    # Resource constants
    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="http_resource")
    EXTRACTOR: ClassVar[Tag | None] = Tag(category="extractor", value="requests")
    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = HttpInputsValidator

    # Http constants
    URI_TEMPLATE: ClassVar[str] = ""
    METHOD: ClassVar[HttpMethod] = HttpMethod.GET
    PARAMETERS: ClassVar[dict[str, str] | None] = {}
    DATA: ClassVar[dict[str, Any] | None] = {}
    HEADERS: ClassVar[dict[str, str]] = {}
    MODE: ClassVar[DataMode] = DataMode.NONE

    #####################
    # Http implementation
    #####################

    def headers(self, *args: Any, **kwargs: Any) -> dict[str, str]:
        """
        Returns the dictionary that should be used as headers for the request the resource will make.
        By default this is the dictionary from the ``HEADERS`` attribute.
        """
        return dict(self.HEADERS)

    def parameters(self) -> dict[str, str]:
        """
        Returns the dictionary that should be added as HTTP query parameters for the request the resource will make.
        Add f-string syntax to the parameter keys or values to make them dynamic.
        """
        if self.PARAMETERS is None:  # some HttpResources like URLResource disallow dynamic PARAMETERS
            return {}
        return dict(self.PARAMETERS)

    def data(self, **kwargs: Any) -> dict[str, Any] | list[Any] | DataBody | list[DataPart]:
        """
        Returns the body payload for the HTTP request. By default this merges the ``DATA`` class attribute with kwargs.
        """
        if self.DATA is None:  # some HttpResources like most GET centered resources disallow dynamic DATA
            return {}
        data = dict(self.DATA)
        data.update(**kwargs)
        return data

    def _create_url(self, *args: Any, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        """
        Build a URL from ``URI_TEMPLATE`` and return remaining kwargs not used in template substitution.

        These are the steps that this method makes:

        1) Start from ``URI_TEMPLATE`` and merge query parameters
           - Parse query params already present in ``URI_TEMPLATE``.
           - Merge in values from ``self.parameters()``.
           - Rebuild the template URL with the merged query string.

        2) Validate placeholders before formatting
           - Parse placeholders from the merged template URL.
           - Positional validation:
             * supports automatic placeholders: ``{}``
             * supports numbered placeholders: ``{0}``, ``{1}``, ...
             * rejects mixing automatic and numbered placeholders
             * enforces exact positional argument count
           - Named validation:
             * all named placeholders (e.g. ``{example}``) must be present in ``kwargs``
             * missing names raise ``KeyError``

        3) Format URL and compute unused kwargs
           - Format with ``str.format(*args, **template_kwargs)``.
           - Return kwargs not used in named placeholder substitution.

        Returns the formatted URL and unused kwargs (safe to pass to body/data construction).
        """
        # Add parameters to the URI_TEMPLATE to allow dynamic replacement
        split_url = urlsplit(self.URI_TEMPLATE)
        params = dict[str, str](parse_qsl(split_url.query, keep_blank_values=True))
        parameters = self.parameters()
        params.update(parameters)
        query = urlencode(params, doseq=True, safe="{}")
        uri_template = urlunsplit((split_url.scheme, split_url.netloc, split_url.path, query, split_url.fragment))

        # Validate inputs and replace f-string placeholders in uri_template
        field_names = []
        for _, field_name, _, _ in Formatter().parse(uri_template):
            if field_name is not None:
                field_names.append(field_name)

        auto_positional_count = sum(1 for field_name in field_names if field_name == "")
        numbered_positions = sorted(
            int(field_name)
            for field_name in field_names
            if field_name.isdigit()
        )
        named_fields = {
            field_name
            for field_name in field_names
            if field_name and not field_name.isdigit()
        }

        if auto_positional_count and numbered_positions:
            raise ValueError("URI_TEMPLATE cannot mix automatic '{}' and numbered '{0}' positional placeholders.")

        if auto_positional_count:
            expected_args = auto_positional_count
            if len(args) != expected_args:
                raise ValueError(
                    f"URI_TEMPLATE expects exactly {expected_args} positional args, got {len(args)}."
                )
        elif numbered_positions:
            expected_args = numbered_positions[-1] + 1
            if len(args) != expected_args:
                raise ValueError(
                    f"URI_TEMPLATE expects exactly {expected_args} positional args, got {len(args)}."
                )
        elif args:
            raise ValueError(f"URI_TEMPLATE expects no positional args, got {len(args)}.")

        missing = sorted(name for name in named_fields if name not in kwargs)
        if missing:
            raise KeyError(f"Missing URI_TEMPLATE variables: {', '.join(missing)}")

        template_kwargs = {key: kwargs[key] for key in named_fields}
        formatted_url = uri_template.format(*args, **template_kwargs)
        unused_kwargs = {key: value for key, value in kwargs.items() if key not in named_fields}

        # Return the formatted URL and unused kwargs
        return formatted_url, unused_kwargs

    @staticmethod
    def uri_from_url(url: str) -> str:
        """
        Given a URL this method will strip the protocol and sort the parameters.
        That way a database lookup for a URL will always return URL's that logically match that URL.
        """
        split_url = urlsplit(url)
        params = sorted(parse_qsl(split_url.query, keep_blank_values=True), key=lambda item: item[0])
        normalized_url = urlunsplit((
            split_url.scheme,
            split_url.netloc,
            split_url.path,
            urlencode(params, doseq=True),
            split_url.fragment,
        ))
        if split_url.scheme:
            return normalized_url.replace(f"{split_url.scheme}://", "", 1)
        return normalized_url

    #####################
    # Auth
    #####################

    def auth_headers(self) -> dict[str, str]:
        """
        Returns the dictionary that should be used as authentication headers for the request the resource will make.
        Override this method in your own class to add authentication.
        By default this method returns an empty dictionary meaning there are no authentication headers.

        """
        return {}

    def auth_parameters(self) -> dict[str, str]:
        """
        Returns the dictionary that should be used as authentication parameters for the request the resource will make.
        Override this method in your own class to add authentication.
        By default this method returns an empty dictionary meaning there are no authentication parameters.

        """
        return {}

    #####################
    # Resource protocol
    #####################

    def prepare_inputs(self, inputs: InputsValidator) -> HttpSignature:
        secure_inputs = inputs.model_dump(mode="python")
        sensitive_inputs = inputs.model_dump(
            mode="python",
            context={"security_level": InputsSecurityLevel.SENSITIVE},
        )
        secure_args = tuple(secure_inputs["args"])
        secure_kwargs = dict(secure_inputs["kwargs"])
        sensitive_kwargs = dict(sensitive_inputs["kwargs"])
        method = HttpMethod(inputs.get_argument("method") or self.config.method or self.METHOD)
        positional_names = self.INPUTS_VALIDATOR.POSITIONAL_NAMES
        if positional_names and positional_names[0] == "method":
            url_arguments = secure_args[1:]
        else:
            url_arguments = secure_args[len(positional_names):]
        url, data_arguments = self._create_url(*url_arguments, **secure_kwargs)
        auth = HttpAuth(
            headers=self.auth_headers(),
            parameters=self.auth_parameters(),
            data=sensitive_kwargs,
        )
        return HttpSignature(
            uri=self.uri_from_url(url),
            args=secure_args,
            kwargs=secure_kwargs,
            data=self.data(**data_arguments) if method != HttpMethod.GET or self.config.allow_get_body else {},
            type=self.type.value,
            method=method,
            url=url,
            headers=self.headers(*secure_args, **secure_kwargs),
            auth=auth if auth.headers or auth.parameters or auth.data else None,
            mode=self.MODE,
        )

    @property
    def success(self) -> bool:
        """
        Returns True if status is within HTTP success range
        """
        return self.status is not None and 200 <= self.status < 209

    @property
    def content(self) -> tuple[str | None, Any]:
        if self.result is None:
            return None, None
        media_type = self.result.media_type
        body = self.result.get_body()
        if body is None or isinstance(body, bytes):
            return media_type, body
        # NDJSON is also JSON, so it gets checked first
        if is_ndjson_media_type(media_type):
            return media_type, loads_ndjson(body)
        if is_json_media_type(media_type):
            return media_type, json.loads(body)
        if media_type == "text/html":
            return media_type, BeautifulSoup(body, "html.parser")
        if media_type in {"text/xml", "application/xml"}:
            return media_type, BeautifulSoup(body, "xml")
        return media_type, body

    def handle_errors(self) -> None:
        """
        Raises exceptions upon error statuses
        Override this method to raise exceptions for your own error states.
        By default it raises the ``DGHttpError40X`` and ``DGHttpError50X`` exceptions for statuses.
        """
        class_name = self.__class__.__name__
        errors = self.result.errors if self.result and self.result.errors is not None else ""
        if self.status >= 500:
            message = f"{class_name} > {self.status} \n\n {errors}"
            raise DGHttpError50X(message, resource=self)
        elif self.status >= 400:
            message = f"{class_name} > {self.status} \n\n {errors}"
            raise DGHttpError40X(message, resource=self)
        else:
            return None


class URLInputsValidator(InputsValidator):
    POSITIONAL_NAMES = ("url",)
    url: HttpUrl


class URLResource(HttpResource):

    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = URLInputsValidator
    MODE = DataMode.NONE

    def prepare_inputs(self, inputs: InputsValidator) -> HttpSignature:
        url = str(inputs.get_argument("url"))
        auth = HttpAuth(headers=self.auth_headers(), parameters={})
        return HttpSignature(
            uri=self.uri_from_url(url),
            args=inputs.args,
            kwargs=inputs.kwargs,
            data={},
            type=self.type.value,
            method=HttpMethod.GET,
            url=url,
            headers=self.headers(*inputs.args, **inputs.kwargs),
            auth=auth if auth.headers else None,
            mode=self.MODE,
        )


class MicroServiceInputsValidator(HttpInputsValidator):
    protocol: str | None = None
    host: str | None = None
    path: str | None = None


class MicroServiceResource(HttpResource):

    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="micro_service")
    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = MicroServiceInputsValidator
    MICRO_SERVICE: ClassVar[str | None] = None
    URI_TEMPLATE: ClassVar[str] = "{protocol}://{host}{path}"

    def prepare_inputs(self, inputs: InputsValidator) -> HttpSignature:
        # Try to load micro service configuration and assert correctness
        assert self.MICRO_SERVICE is not None, \
            "You should specify a micro service name under the MICRO_SERVICE attribute"
        connection = self.config.connections.get(self.MICRO_SERVICE, None)
        assert connection is not None, \
            '"{}" is an unknown micro service in the "connections" configuration. ' \
            'Is it added through register_defaults?'.format(self.MICRO_SERVICE)
        protocol = connection.get("protocol", None)
        host = connection.get("host", None)
        path = connection.get("path", None)
        assert protocol, "A protocol should be specified in the micro service configuration."
        assert host, "A host should be specified in the micro service configuration"
        assert path, "A path should be specified in the micro service configuration"
        # Build the signature for the micro service
        micro_service_kwargs = {
            "protocol": protocol,
            "host": host,
            "path": path,
        }
        micro_service_kwargs.update(**inputs.kwargs)
        micro_service_inputs = self.INPUTS_VALIDATOR.from_inputs(*inputs.args, **micro_service_kwargs)
        return super().prepare_inputs(micro_service_inputs)


__all__ = [
    "HttpInputsValidator",
    "HttpResource",
    "URLInputsValidator",
    "URLResource",
    "MicroServiceInputsValidator",
    "MicroServiceResource",
]
