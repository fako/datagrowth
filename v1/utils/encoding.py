import codecs
import re

from datagrowth.utils.data import get_media_type, is_json_media_type, is_xml_media_type


# Byte order marks that identify an encoding regardless of what headers say.
BYTE_ORDER_MARKS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF8, "utf-8-sig"),
    (codecs.BOM_UTF32_LE, "utf-32"),
    (codecs.BOM_UTF32_BE, "utf-32"),
    (codecs.BOM_UTF16_LE, "utf-16"),
    (codecs.BOM_UTF16_BE, "utf-16"),
)
# Only the start of a document gets searched for an in-document charset declaration.
CHARSET_SNIFF_LENGTH = 1024
HTML_CHARSET_PATTERN = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.IGNORECASE)
XML_ENCODING_PATTERN = re.compile(rb"""<\?xml[^>]+encoding\s*=\s*["']([A-Za-z0-9._:-]+)["']""", re.IGNORECASE)
# Undeclared text that isn't valid UTF-8 is most likely legacy Western text.
LEGACY_FALLBACK_CHARSET = "cp1252"


def get_content_type_charset(content_type: str | None) -> str | None:
    """
    Returns the codec name for the charset parameter of a Content-Type value.
    Absent, empty and unknown charsets all return None.
    """
    for parameter in (content_type or "").split(";")[1:]:
        name, _, value = parameter.partition("=")
        if name.strip().lower() == "charset":
            return _normalize_charset(value.strip().strip("\"'"))
    return None


def _normalize_charset(charset: str | bytes | None) -> str | None:
    if not charset:
        return None
    if isinstance(charset, bytes):
        charset = charset.decode("ascii", "replace")
    try:
        codec = codecs.lookup(charset).name
    except LookupError:
        return None
    # Decoding UTF-8 as utf-8-sig strips a byte order mark, which json.loads and others choke on.
    return "utf-8-sig" if codec == "utf-8" else codec


def _sniff_document_charset(data: bytes, media_type: str) -> str | None:
    head = data[:CHARSET_SNIFF_LENGTH]
    if media_type == "text/html":
        match = HTML_CHARSET_PATTERN.search(head)
    elif is_xml_media_type(media_type):
        match = XML_ENCODING_PATTERN.search(head)
    else:
        return None
    return _normalize_charset(match.group(1)) if match else None


def decode_text_body(data: bytes, content_type: str | None) -> str:
    """
    Decodes a text body. In order of preference:
    a byte order mark, the Content-Type charset, an in-document declaration (HTML and XML),
    UTF-8 when it decodes cleanly (always for JSON, see RFC 8259) and finally windows-1252.
    Charset detection libraries were tried, but guess wrong on short bodies (French became Central European),
    while windows-1252 is what browsers fall back to for undeclared legacy text in most locales.
    Note that requests' Response.encoding is deliberately not used,
    because it reports ISO-8859-1 for any text/* response without a charset.
    """
    for mark, bom_codec in BYTE_ORDER_MARKS:
        if data.startswith(mark):
            return data.decode(bom_codec, "replace")
    media_type = get_media_type(content_type)
    charset = get_content_type_charset(content_type) or _sniff_document_charset(data, media_type)
    if charset is not None:
        return data.decode(charset, "replace")
    if is_json_media_type(media_type):
        return data.decode("utf-8", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(LEGACY_FALLBACK_CHARSET, "replace")


def looks_like_text(data: bytes) -> bool:
    """
    Returns True when data without a known media type can safely be treated as text:
    clean UTF-8 without NUL bytes.
    """
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True
