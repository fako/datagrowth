from __future__ import annotations

import json
import base64
from typing import Any, ClassVar, Type
from unittest.mock import Mock
from pathlib import Path
import pytest
import requests
from bs4 import BeautifulSoup
from requests.models import Response
from requests.structures import CaseInsensitiveDict
from pydantic import ValidationError

from datagrowth.registry import Tag
from datagrowth.exceptions import DGHttpError40X, DGHttpError50X
from datagrowth.signatures import DataBody, DataMode, DataPart, InputsValidator
from datagrowth.resources.pydantic import Result
from datagrowth.resources.http.signature import HttpSignature, HttpMethod, HttpAuth
from datagrowth.resources.http.pydantic import HttpResource, HttpInputsValidator
from datagrowth.resources.http.extractors.requests import RequestsExtractor


class ExampleHttpInputsValidator(HttpInputsValidator):
    POSITIONAL_NAMES: ClassVar[tuple[str, ...]] = ("method", "resource_type")
    resource_type: str
    slug: str
    page: int
    query: str | None = None


class ExampleDataInputsValidator(HttpInputsValidator):
    file: str | None = None


class LoginInputsValidator(HttpInputsValidator):
    SENSITIVE_NAMES = ("password",)

    username: str
    password: str


class HttpResourceMock(HttpResource):

    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="resource_http_mock")
    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = ExampleHttpInputsValidator
    URI_TEMPLATE: ClassVar[str] = "https://example.com/{}/{slug}"
    PARAMETERS: ClassVar[dict[str, str] | None] = {
        "source": "tests",
        "page": "{page}",
    }
    HEADERS: ClassVar[dict[str, str]] = {
        "Accept": "application/json"
    }
    MODE: ClassVar[DataMode] = DataMode.JSON


class HttpResourceAuthMock(HttpResourceMock):

    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="resource_http_auth_mock")

    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": "Bearer super-secret-token"}

    def auth_parameters(self) -> dict[str, str]:
        return {"api_key": "super-secret-key"}


class HttpResourceDataMock(HttpResource):

    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="resource_http_data_mock")
    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = ExampleDataInputsValidator
    STORAGE: ClassVar[Tag | None] = Tag(category="storage", value="file_system")
    URI_TEMPLATE: ClassVar[str] = "https://example.com/upload"
    MODE: ClassVar[DataMode] = DataMode.DATA

    def data(self, **kwargs: Any) -> DataBody:
        return DataBody(content=f"file://{kwargs['file']}")


class HttpResourceDataNoStorageMock(HttpResource):

    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="resource_http_data_no_storage_mock")
    URI_TEMPLATE: ClassVar[str] = "https://example.com/upload"
    MODE: ClassVar[DataMode] = DataMode.DATA

    def data(self, **kwargs: Any) -> DataBody:
        return DataBody(content=f"{base64.b64encode(b'payload-bytes').decode('ascii')}")


class HttpLoginResourceMock(HttpResource):
    NAMESPACE: ClassVar[Tag] = Tag(category="namespace", value="resource_http_login_mock")
    INPUTS_VALIDATOR: ClassVar[Type[InputsValidator]] = LoginInputsValidator
    URI_TEMPLATE: ClassVar[str] = "https://example.com/login"
    METHOD: ClassVar[HttpMethod] = HttpMethod.POST
    MODE: ClassVar[DataMode] = DataMode.NONE

    def data(self, **kwargs: Any) -> dict[str, Any]:
        return {"username": kwargs.get("username"), "password": kwargs.get("password"), "next": "/admin/"}


def make_response(status_code: int, body: bytes | str, headers: dict[str, str] | None = None) -> Response:
    response = Response()
    response.status_code = status_code
    response.headers = CaseInsensitiveDict(headers or {"content-type": "application/json"})
    response._content = body.encode("utf-8") if isinstance(body, str) else body  # noqa: SLF001
    return response


@pytest.fixture
def mocked_session() -> Mock:
    session = Mock(spec=requests.Session)
    real_session = requests.Session()
    session.prepare_request.side_effect = real_session.prepare_request
    return session


@pytest.fixture
def resource(mocked_session: Mock) -> HttpResourceMock:
    resource = HttpResourceMock()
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
def data_resource(mocked_session: Mock, tmp_path: Path) -> HttpResourceDataMock:
    resource = HttpResourceDataMock()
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
    assert resource.storage is not None
    resource.storage.config.update({
        "allow_read": True,
        "allow_write": True,
        "allow_save": False,
        "allow_load": False,
        "snapshots": False,
        "directories": {
            "project": None,
            "data": str(tmp_path / "data"),
            "snapshots": str(tmp_path / "snapshots"),
            "tmp": str(tmp_path / "tmp"),
        },
    })
    return resource


# ==============================
# validate_inputs
# ==============================

def test_validate_inputs_accepts_supported_http_methods(resource: HttpResourceMock) -> None:
    for method in ("get", "post", "put", "head", "patch"):
        inputs = ExampleHttpInputsValidator.from_inputs(method, "books", slug="python", page="1")
        assert inputs.args[0] == method


def test_validate_inputs_rejects_unsupported_method(resource: HttpResourceMock) -> None:
    with pytest.raises(ValidationError, match="type=enum, input_value='delete'"):
        ExampleHttpInputsValidator.from_inputs("delete", "books", slug="python", page="1")


def test_validate_inputs_rejects_empty_call(resource: HttpResourceMock) -> None:
    with pytest.raises(ValidationError, match="type=missing"):
        ExampleHttpInputsValidator.from_inputs()


def test_validate_inputs_accepts_positional_args_as_kwargs(resource: HttpResourceMock) -> None:
    inputs = ExampleHttpInputsValidator.from_inputs(resource_type="books", slug="python", page="1", method="post")
    assert inputs.args == ("post", "books",)
    assert inputs.kwargs == {"page": 1, "slug": "python", "method": HttpMethod.POST, "resource_type": "books"}


# ==============================
# prepare_extract
# ==============================


def test_prepare_inputs_creates_http_signature_with_template_data(resource: HttpResourceMock) -> None:
    signature = resource.prepare_extract("get", "books", slug="python", page="2")

    assert isinstance(signature, HttpSignature)
    assert signature.url == "https://example.com/books/python?source=tests&page=2"
    assert signature.uri == "example.com/books/python?page=2&source=tests"
    assert signature.mode == DataMode.JSON
    assert signature.data == {}
    assert signature.headers == {"Accept": "application/json"}


def test_prepare_inputs_rejects_missing_url_placeholders(resource: HttpResourceMock) -> None:
    with pytest.raises(ValidationError, match="type=missing"):
        resource.prepare_extract("get")  # missing args

    with pytest.raises(ValidationError, match="type=missing"):
        resource.prepare_extract("get", "books")  # missing kwargs


def test_prepare_inputs_includes_auth_but_excludes_it_from_dump(mocked_session: Mock) -> None:
    resource = HttpResourceAuthMock()
    assert isinstance(resource.extractor, RequestsExtractor)
    resource.extractor.set_session(mocked_session)
    signature = resource.prepare_extract("get", "books", slug="python", page="2")

    assert signature.auth == HttpAuth(
        headers={"Authorization": "Bearer super-secret-token"},
        parameters={"api_key": "super-secret-key"},
    )
    dumped_signature = signature.model_dump()
    assert "auth" not in dumped_signature
    assert "super-secret-token" not in str(dumped_signature)
    assert "super-secret-key" not in str(dumped_signature)


# ==============================
# extract
# ==============================

def test_resource_extract_get_uses_requests_extractor(resource: HttpResourceMock, mocked_session: Mock) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")

    extracted_resource = resource.extract("get", "books", slug="python", page="1")

    assert isinstance(extracted_resource, HttpResourceMock)
    assert extracted_resource.status == 200
    assert extracted_resource.success is True
    assert extracted_resource.result is not None
    assert extracted_resource.result.content_type == "application/json"
    assert extracted_resource.result.body == "{\"ok\": true}"
    content_type, data = extracted_resource.content
    assert content_type == "application/json"
    assert data == {"ok": True}
    assert extracted_resource.signature is not None
    assert extracted_resource.signature.url == "https://example.com/books/python?source=tests&page=1"
    mocked_session.send.assert_called_once()
    prepared_request = mocked_session.send.call_args.args[0]
    assert prepared_request.method == "GET"
    assert prepared_request.url == "https://example.com/books/python?source=tests&page=1"


def test_resource_extract_new_signature_gets_new_id(resource: HttpResourceMock, mocked_session: Mock) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")

    first = resource.extract("get", "books", slug="python", page="1")
    assert first.signature is not None
    first_id, first_hash = first.id, first.signature.hash

    same = first.extract("get", "books", slug="python", page="1")
    assert same.id == first_id

    second = first.extract("get", "books", slug="python", page="2")
    assert second.signature is not None
    assert second.signature.hash != first_hash
    assert second.id != first_id


def test_resource_extract_applies_auth_to_request_not_signature_dump(mocked_session: Mock) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    resource = HttpResourceAuthMock()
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

    extracted_resource = resource.extract("get", "books", slug="python", page="1")

    assert extracted_resource.signature is not None
    dumped_signature = extracted_resource.signature.model_dump()
    assert "auth" not in dumped_signature
    prepared_request = mocked_session.send.call_args.args[0]
    assert prepared_request.headers["Authorization"] == "Bearer super-secret-token"
    assert prepared_request.url == "https://example.com/books/python?source=tests&page=1&api_key=super-secret-key"


def test_resource_extract_post_sends_json_data(resource: HttpResourceMock, mocked_session: Mock) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")

    _ = resource.extract("post", "books", slug="python", page="1", query="django")

    mocked_session.send.assert_called_once()
    prepared_request = mocked_session.send.call_args.args[0]
    assert prepared_request.method == "POST"
    assert prepared_request.url == "https://example.com/books/python?source=tests&page=1"
    body = prepared_request.body
    body_str = body if isinstance(body, str) else body.decode("utf-8")
    assert json.loads(body_str) == {"query": "django"}


def test_requests_extractor_treats_multipart_part_without_content_type_as_form_data(resource: HttpResourceMock) -> None:
    assert isinstance(resource.extractor, RequestsExtractor)
    signature = HttpSignature(
        uri="https://example.com/upload",
        method=HttpMethod.POST,
        url="https://example.com/upload",
        mode=DataMode.MULTIPART,
        data=[DataPart(name="description", content="plain text")],
    )
    signature.set_data_parts([{
        "name": "description",
        "content": "plain text",
        "content_type": None,
        "filename": None,
    }])

    request = resource.extractor._to_request(signature)

    assert request.data == {"description": "plain text"}
    assert not request.files


def test_resource_extract_sends_sensitive_form_data_without_persisting_it(mocked_session: Mock) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    resource = HttpLoginResourceMock()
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

    extracted = resource.extract(username="admin", password="adminpass")

    prepared_request = mocked_session.send.call_args.args[0]
    assert prepared_request.body == "username=admin&password=adminpass&next=%2Fadmin%2F"
    assert extracted.signature is not None
    dumped = extracted.model_dump_json()
    assert "adminpass" not in dumped
    assert extracted.signature.kwargs == {"username": "admin"}


def test_sensitive_auth_data_does_not_change_signature_hash() -> None:
    resource = HttpLoginResourceMock()

    first = resource.prepare_extract(username="admin", password="first-password")
    second = resource.prepare_extract(username="admin", password="second-password")

    assert first.hash == second.hash


def test_resource_extract_data_mode_sends_resolved_base64_payload(mocked_session: Mock) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    resource = HttpResourceDataNoStorageMock()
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
    _ = resource.extract("post")
    prepared_request = mocked_session.send.call_args.args[0]
    assert prepared_request.body == b"payload-bytes"


def test_resource_extract_data_mode_uses_hydrated_signature_data(data_resource: HttpResourceDataMock,
                                                                 mocked_session: Mock, tmp_path: Path) -> None:
    mocked_session.send.return_value = make_response(200, "{\"ok\": true}")
    payload_path = tmp_path / "payload.bin"
    payload_path.write_bytes(b"payload-bytes")

    _ = data_resource.extract("post", file=str(payload_path))
    prepared_request = mocked_session.send.call_args.args[0]
    assert prepared_request.body == b"payload-bytes"


def test_resource_extract_retries_on_retryable_status(resource: HttpResourceMock, mocked_session: Mock) -> None:
    assert isinstance(resource.extractor, RequestsExtractor)
    resource.extractor.config.update({"backoff_delays": [0]})
    mocked_session.send.side_effect = [
        make_response(502, "{\"error\": true}"),
        make_response(200, "{\"ok\": true}"),
    ]

    extracted_resource = resource.extract("get", "books", slug="python", page="1")

    assert extracted_resource.status == 200
    assert mocked_session.send.call_count == 2


def test_resource_extract_keeps_binary_bodies(resource: HttpResourceMock, mocked_session: Mock) -> None:
    pdf = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n" + bytes(range(256))
    mocked_session.send.return_value = make_response(200, pdf, {"content-type": "application/pdf"})

    extracted_resource = resource.extract("get", "books", slug="python", page="1")

    assert extracted_resource.result is not None
    assert extracted_resource.result.body_encoding == "base64"
    assert extracted_resource.content == ("application/pdf", pdf)


def test_resource_extract_ignores_response_encoding(resource: HttpResourceMock, mocked_session: Mock) -> None:
    response = make_response(200, "<p>café €</p>", {"content-type": "text/html"})
    # Requests reports ISO-8859-1 for any text/* response without a charset, which would garble this UTF-8 body
    assert requests.utils.get_encoding_from_headers(response.headers) == "ISO-8859-1"
    mocked_session.send.return_value = response

    extracted_resource = resource.extract("get", "books", slug="python", page="1")

    assert extracted_resource.result is not None
    assert extracted_resource.result.get_body() == "<p>café €</p>"


# ==============================
# results, success, errors
# ==============================


def test_resource_success_property_depends_on_http_status(resource: HttpResourceMock) -> None:
    resource.status = 200
    resource.result = None
    assert resource.success is True
    resource.status = 208
    assert resource.success is True
    resource.status = 404
    assert resource.success is False


def test_resource_content_parses_body_on_non_success(resource: HttpResourceMock) -> None:
    resource.status = 404
    resource.result = Result(
        content_type="application/json",
        body="{\"ok\": false}",
        errors="{\"error\": \"not found\"}",
    )

    content_type, data = resource.content
    assert content_type == "application/json"
    assert data == {"ok": False}


def test_resource_content_returns_media_type(resource: HttpResourceMock) -> None:
    resource.status = 200
    resource.result = Result(content_type="Application/JSON; charset=utf-8", body="{\"ok\": true}")

    assert resource.content == ("application/json", {"ok": True})


def test_resource_content_parses_ndjson(resource: HttpResourceMock) -> None:
    resource.status = 200
    resource.result = Result(content_type="application/x-ndjson", body="{\"id\": 1}\n{\"id\": 2}\n")

    assert resource.content == ("application/x-ndjson", [{"id": 1}, {"id": 2}])


def test_resource_content_returns_binary_bodies_as_bytes(resource: HttpResourceMock) -> None:
    resource.status = 200
    resource.result = Result.from_bytes("application/pdf", {}, b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")

    assert resource.content == ("application/pdf", b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")


@pytest.mark.parametrize("content_type", ["text/html", "text/xml", "application/xml"])
def test_resource_content_parses_markup(resource: HttpResourceMock, content_type: str) -> None:
    resource.status = 200
    resource.result = Result(content_type=content_type, body="<root><p>text</p></root>")

    media_type, data = resource.content
    assert media_type == content_type
    assert isinstance(data, BeautifulSoup)
    paragraph = data.find("p")
    assert paragraph is not None and paragraph.text == "text"


def test_resource_content_returns_other_text_as_str(resource: HttpResourceMock) -> None:
    resource.status = 200
    resource.result = Result(content_type="text/plain", body="text")

    assert resource.content == ("text/plain", "text")


def test_resource_content_without_body(resource: HttpResourceMock) -> None:
    resource.status = 200
    resource.result = Result(content_type="application/pdf")

    assert resource.content == ("application/pdf", None)


def test_resource_handle_errors_raises_40x(resource: HttpResourceMock) -> None:
    resource.status = 404
    resource.result = Result(content_type="application/json", body="missing", errors=None)

    with pytest.raises(DGHttpError40X, match="HttpResourceMock > 404"):
        resource.handle_errors()


def test_resource_handle_errors_raises_50x(resource: HttpResourceMock) -> None:
    resource.status = 500
    resource.result = Result(content_type="application/json", body="server exploded", errors=None)

    with pytest.raises(DGHttpError50X, match="HttpResourceMock > 500"):
        resource.handle_errors()


def test_resource_handle_errors_returns_true_for_success(resource: HttpResourceMock) -> None:
    resource.status = 200
    resource.result = Result(content_type="application/json", body="{\"ok\": true}", errors=None)

    assert resource.handle_errors() is None
