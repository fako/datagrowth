from typing import Any, Callable

import re
import copy
import json


# Deprecated: use is_json_media_type instead. Kept for code that still imports it.
JSON_MIMETYPE_PATTERN = re.compile("application/(.*)json")


def reach(path: str | None, data: Any, default: Any = None, default_factory: Callable[[], Any] | None = None) -> Any:
    """
    Reach takes a path and data structure. It will return the value from the data structure belonging to the path.

    Paths are essentially multiple keys or indexes separated by ``.`` and start with ``$``.
    Each part of a path should correspond to another level in the structure given.

    Example data structure::

        {
            "test": {"test": "second level test"},
            "list of tests": ["test0","test1","test2"]
        }

    In the example above ``$.test.test`` as path would return "second level test"
    while ``$.test.1`` as path would return "test1".

    Reach will return None if path does not lead to a value in the data structure
    or the data structure entirely if path matches ``$``.

    :param path: (str) a key path starting with ``$`` to find in the data structure
    :param data: (dict, list or tuple) a data structure to search
    :param default: (any) default value to return if no value was found, defaults to None
    :param default_factory: (callable) factory for default value to return if no value was found
    :return: value corresponding to path in data structure or the default
    """

    if path == "$":
        return data
    elif path is not None and (not path.startswith("$.") or len(path) < 3):
        raise ValueError("Reach needs a path starting with $ followed by a dot and a key")
    elif path is not None:
        path = path[2:]

    # First we check whether we really get a structure we can use
    if path is None:
        return data
    if not isinstance(data, (dict, list, tuple)):
        raise TypeError(f"Reach needs dict, list or tuple as input, got {type(data)} instead")

    # Then we validate inputs for defaults
    if default is not None and default_factory is not None:
        raise ValueError("Reach can't compute a default value if default and default_factory are both specified.")
    if default_factory and not isinstance(default_factory, Callable):
        raise TypeError("Reach expects default_factory to be a Callable.")

    # We make a copy of the input for later reference
    root: Any = copy.deepcopy(data)

    # We split the path and see how far we get with using it as key/index
    try:
        current: Any = data
        for part in path.split('.'):
            if part.isdigit():
                current = current[int(part)]
            else:
                current = current[part]
        else:
            return current

    except (IndexError, KeyError, TypeError):
        pass

    # We try the path as key/index or return the default.
    lookup_key: int | str = int(path) if path.isdigit() else path
    default_value = default_factory() if default_factory is not None else default
    return root[lookup_key] if lookup_key in root else default_value


def override_dict(parent, child):
    """
    A convenience function that will copy parent and then copy any items of child to that copy.

    :param parent: (dict) the source dictionary to use as a base
    :param child: (dict) a dictionary with items that should be added/overridden
    :return: a copy of parent with added/overridden items from child
    """
    assert isinstance(parent, dict), "The parent is not a dictionary."
    assert isinstance(child, dict), "The child is not a dictionary"
    return dict(parent.copy(), **child)


TEXT_MEDIA_TYPES = frozenset({
    "application/javascript",
    "application/x-www-form-urlencoded",
})
# Newline delimited JSON and JSON Lines are the same format under different names.
NDJSON_SUBTYPES = frozenset({"ndjson", "x-ndjson", "jsonl", "x-jsonl", "jsonlines", "x-jsonlines"})
# Splits subtypes like "ld+json", "x-json" and "x-amz-json-1.1" into tokens that may contain "json".
SUBTYPE_TOKEN_SEPARATORS = re.compile(r"[-+.]")


def get_media_type(content_type: str | None) -> str:
    """
    Returns the media type of a Content-Type value lowercased and without parameters.
    An empty or missing value becomes "unknown/unknown".
    """
    media_type = (content_type or "").split(";", 1)[0].strip().lower()
    return media_type or "unknown/unknown"


def is_json_media_type(content_type: str | None) -> bool:
    """
    Returns True for application and text media types that hold JSON, which includes NDJSON.
    Matches "json" as a token of the subtype, like "json", "x-json", "ld+json" or "x-amz-json-1.1".
    """
    media_type = get_media_type(content_type)
    main_type, _, subtype = media_type.partition("/")
    if main_type not in ("application", "text"):
        return False
    return "json" in SUBTYPE_TOKEN_SEPARATORS.split(subtype) or subtype in NDJSON_SUBTYPES


def is_ndjson_media_type(content_type: str | None) -> bool:
    """
    Returns True for newline delimited JSON, also known as JSON Lines.
    """
    media_type = get_media_type(content_type)
    main_type, _, subtype = media_type.partition("/")
    return main_type in ("application", "text") and subtype in NDJSON_SUBTYPES


def is_json_mimetype(mimetype: str | None) -> bool:
    """
    Deprecated: use is_json_media_type instead. Kept for code that still imports it.
    """
    return is_json_media_type(mimetype)


def is_xml_media_type(content_type: str | None) -> bool:
    media_type = get_media_type(content_type)
    return media_type in ("application/xml", "text/xml") or media_type.endswith("+xml")


def is_text_media_type(content_type: str | None) -> bool:
    """
    Returns True for media types whose bodies are text and should get decoded to str.
    Unknown media types return False; callers decide whether to sniff those.
    """
    media_type = get_media_type(content_type)
    return (
        media_type.startswith("text/")
        or is_json_media_type(media_type)
        or is_xml_media_type(media_type)
        or media_type in TEXT_MEDIA_TYPES
    )


def loads_ndjson(data: str | bytes) -> list[Any]:
    """
    Parses newline delimited JSON (JSON Lines) into a list with one item per line.
    Empty lines are skipped, which includes the trailing newline. Lines may end with CRLF.
    Only line feeds separate records, other Unicode line breaks can be part of a JSON string.

    TODO: needs to iterate instead of load into memory
    """
    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    return [json.loads(line) for line in data.split("\n") if line.strip()]
