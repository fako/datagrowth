"""
Tests for the Result interface: creating Results from raw bodies, reading their body and parsing their Content-Type.
How text gets decoded is tested in tests/utils/test_encodings.py.
"""
import pytest

from datagrowth.resources.pydantic import Result


PDF_BYTES = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n" + bytes(range(256)) + b"\n%%EOF\n"


# ==============================
# from_bytes
# ==============================


@pytest.mark.parametrize("content_type", ["text/plain", "application/json", "application/xml"])
def test_from_bytes_stores_text_as_text(content_type: str) -> None:
    result = Result.from_bytes(content_type, {}, b"text")
    assert result.body_encoding == "text"
    assert result.body == "text"
    assert result.get_body() == "text"


def test_from_bytes_decodes_with_content_type() -> None:
    result = Result.from_bytes("text/plain; charset=ISO-8859-1", {}, "café".encode("latin-1"))
    assert result.get_body() == "café"


@pytest.mark.parametrize("content_type", ["application/pdf", "image/png", "application/octet-stream"])
def test_from_bytes_stores_binary_as_base64(content_type: str) -> None:
    result = Result.from_bytes(content_type, {}, PDF_BYTES)
    assert result.body_encoding == "base64"
    assert result.body is not None and result.body.isascii()
    assert result.get_body() == PDF_BYTES


@pytest.mark.parametrize("content_type", [None, "", "unknown/unknown"])
def test_from_bytes_unknown_media_type(content_type: str | None) -> None:
    text = Result.from_bytes(content_type, {}, b"plain text")
    assert text.content_type == "unknown/unknown"
    assert text.body_encoding == "text"
    assert text.get_body() == "plain text"
    binary = Result.from_bytes(content_type, {}, PDF_BYTES)
    assert binary.body_encoding == "base64"
    assert binary.get_body() == PDF_BYTES


def test_from_bytes_keeps_head() -> None:
    head = {"content-type": "text/plain", "etag": "abc"}
    assert Result.from_bytes("text/plain", head, b"").head == head


@pytest.mark.parametrize("content_type", ["text/plain", "application/pdf"])
def test_from_bytes_without_body(content_type: str) -> None:
    assert Result.from_bytes(content_type, {}, None).get_body() is None


def test_from_bytes_empty_body() -> None:
    assert Result.from_bytes("text/plain", {}, b"").get_body() == ""
    assert Result.from_bytes("application/pdf", {}, b"").get_body() == b""


# ==============================
# get_body and storage
# ==============================


def test_get_body_without_body() -> None:
    assert Result(content_type="application/pdf").get_body() is None


def test_stored_result_without_body_encoding_loads_as_text() -> None:
    result = Result.model_validate({"content_type": "application/json", "head": {}, "body": '{"a": 1}'})
    assert result.body_encoding == "text"
    assert result.get_body() == '{"a": 1}'


def test_binary_result_survives_serialization() -> None:
    result = Result.from_bytes("application/pdf", {}, PDF_BYTES)
    loaded = Result.model_validate_json(result.model_dump_json())
    assert loaded.body_encoding == "base64"
    assert loaded.get_body() == PDF_BYTES


# ==============================
# media_type and charset
# ==============================


@pytest.mark.parametrize("content_type,media_type,charset", [
    ('Text/HTML; Charset="UTF-8"', "text/html", "utf-8-sig"),
    ("text/plain; charset=ISO-8859-1", "text/plain", "iso8859-1"),
    ("application/pdf", "application/pdf", None),
    ("", "unknown/unknown", None),
])
def test_media_type_and_charset(content_type: str, media_type: str, charset: str | None) -> None:
    result = Result(content_type=content_type)
    assert result.content_type == content_type
    assert result.media_type == media_type
    assert result.charset == charset
