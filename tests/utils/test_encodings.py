import codecs

import pytest

from datagrowth.utils.encoding import CHARSET_SNIFF_LENGTH, decode_text_body, get_content_type_charset, looks_like_text


# ==============================
# get_content_type_charset
# ==============================


@pytest.mark.parametrize("content_type,charset", [
    ("text/html; charset=ISO-8859-1", "iso8859-1"),
    ("text/html; charset=latin-1", "iso8859-1"),
    ("text/plain; charset=windows-1252", "cp1252"),
    ("text/plain; format=flowed; charset=us-ascii", "ascii"),
    ('text/html; charset="windows-1252"', "cp1252"),
    ("text/html; charset='windows-1252'", "cp1252"),
    ("text/html;CHARSET = windows-1252 ", "cp1252"),
])
def test_get_content_type_charset(content_type: str, charset: str) -> None:
    assert get_content_type_charset(content_type) == charset


@pytest.mark.parametrize("content_type", ["application/json; charset=utf-8", "text/html; charset=UTF8"])
def test_get_content_type_charset_strips_utf8_byte_order_marks(content_type: str) -> None:
    # Decoding with utf-8-sig removes a byte order mark, which json.loads would otherwise choke on
    assert get_content_type_charset(content_type) == "utf-8-sig"


@pytest.mark.parametrize("content_type", [
    None, "", "text/html", "text/html; format=flowed", "text/html; charset=", "text/html; charset=nonsense",
])
def test_get_content_type_charset_absent_empty_or_unknown(content_type: str | None) -> None:
    assert get_content_type_charset(content_type) is None


# ==============================
# decode_text_body
# ==============================


@pytest.mark.parametrize("data,text", [
    (codecs.BOM_UTF8 + "café".encode("utf-8"), "café"),
    ("café".encode("utf-16"), "café"),  # Python writes a byte order mark for utf-16
    (codecs.BOM_UTF16_BE + "café".encode("utf-16-be"), "café"),
    # The UTF-32 LE mark starts with the UTF-16 LE mark, so UTF-32 has to be checked first
    ("café".encode("utf-32"), "café"),
    (codecs.BOM_UTF32_BE + "café".encode("utf-32-be"), "café"),
])
def test_decode_text_body_byte_order_marks(data: bytes, text: str) -> None:
    assert decode_text_body(data, "text/plain") == text


def test_decode_text_body_byte_order_mark_beats_header() -> None:
    data = codecs.BOM_UTF8 + "café".encode("utf-8")
    assert decode_text_body(data, "text/plain; charset=windows-1252") == "café"


def test_decode_text_body_header_charset() -> None:
    assert decode_text_body("café".encode("latin-1"), "text/plain; charset=ISO-8859-1") == "café"
    assert decode_text_body("€ 6,35".encode("cp1252"), "text/plain; charset=windows-1252") == "€ 6,35"


def test_decode_text_body_header_charset_beats_document() -> None:
    html = '<meta charset="windows-1252"><p>café €</p>'
    assert decode_text_body(html.encode("utf-8"), "text/html; charset=utf-8") == html


@pytest.mark.parametrize("text,charset,content_type", [
    ('<html><head><meta charset="windows-1252"></head><body>€ café</body></html>', "cp1252", "text/html"),
    ("<meta charset=iso-8859-1><p>café</p>", "latin-1", "text/html"),
    ('<meta http-equiv="Content-Type" content="text/html; charset=iso-8859-1"><p>café</p>', "latin-1", "text/html"),
    ('<?xml version="1.0" encoding="ISO-8859-1"?><name>café</name>', "latin-1", "application/xml"),
    ("<?xml version='1.0' encoding='windows-1252'?><name>€</name>", "cp1252", "text/xml"),
    ('<?xml version="1.0" encoding="ISO-8859-1"?><feed>café</feed>', "latin-1", "application/atom+xml"),
])
def test_decode_text_body_document_declaration(text: str, charset: str, content_type: str) -> None:
    assert decode_text_body(text.encode(charset), content_type) == text


def test_decode_text_body_document_declaration_only_for_html_and_xml() -> None:
    # In other media types a declaration is just text, so this UTF-8 body must not get decoded as windows-1252
    text = '<meta charset="windows-1252"> café €'
    assert decode_text_body(text.encode("utf-8"), "text/plain") == text


def test_decode_text_body_document_declaration_only_at_the_start() -> None:
    padding = " " * CHARSET_SNIFF_LENGTH
    html = padding + '<meta charset="iso-8859-1"><p>café €</p>'
    assert decode_text_body(html.encode("utf-8"), "text/html") == html


def test_decode_text_body_unknown_declarations_are_ignored() -> None:
    assert decode_text_body("café".encode("utf-8"), "text/plain; charset=nonsense") == "café"
    html = '<meta charset="nonsense"><p>café</p>'
    assert decode_text_body(html.encode("utf-8"), "text/html") == html


def test_decode_text_body_undeclared_utf8() -> None:
    assert decode_text_body("café €".encode("utf-8"), "text/plain") == "café €"
    assert decode_text_body("café €".encode("utf-8"), None) == "café €"


def test_decode_text_body_undeclared_non_utf8_falls_back_to_windows_1252() -> None:
    text = "Café crème brûlée à la française, “quoted” for € 6,35"
    assert decode_text_body(text.encode("cp1252"), "text/plain") == text


def test_decode_text_body_json_is_always_utf8() -> None:
    # RFC 8259 requires UTF-8 for JSON, so invalid bytes get replaced instead of falling back to windows-1252
    assert decode_text_body(b'{"name": "caf\xe9"}', "application/json") == '{"name": "caf�"}'


def test_decode_text_body_declared_charset_replaces_invalid_bytes() -> None:
    assert decode_text_body(b"caf\xe9", "text/plain; charset=utf-8") == "caf�"


def test_decode_text_body_empty() -> None:
    assert decode_text_body(b"", "text/plain") == ""


# ==============================
# looks_like_text
# ==============================


@pytest.mark.parametrize("data", [b"", b"plain text", "café €".encode("utf-8"), b'{"a": 1}\n'])
def test_looks_like_text(data: bytes) -> None:
    assert looks_like_text(data) is True


@pytest.mark.parametrize("data", [
    b"no\x00text",  # valid UTF-8, but NUL bytes don't occur in text
    "café".encode("utf-16"),
    "café".encode("latin-1"),
    b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n",
    bytes(range(256)),
])
def test_looks_like_text_rejects_binary(data: bytes) -> None:
    assert looks_like_text(data) is False
