from typing import Any
from unittest import TestCase
import json

import pytest

from datagrowth.utils import reach, override_dict, is_json_mimetype
from datagrowth.utils.data import (get_media_type, is_json_media_type, is_ndjson_media_type, is_text_media_type,
                                   is_xml_media_type, loads_ndjson)


class TestPythonReach(TestCase):

    def setUp(self):
        super().setUp()
        self.test_dict = {
            "dict": {
                "test": "nested value",
                "list": ["nested value 0", "nested value 1", "nested value 2"],
                "dict": {"test": "test"}
            },
            "list": ["value 0", "value 1", "value 2"],
            "dotted.key": "another value"
        }
        self.test_list = [
            {"test": "dict in list"}
        ]

    def test_dict_access(self):
        self.assertEqual(reach("$.dict.test", self.test_dict), self.test_dict["dict"]["test"])
        self.assertEqual(reach("$.dict.dict", self.test_dict), self.test_dict["dict"]["dict"])
        self.assertEqual(reach("$.dict.list", self.test_dict), self.test_dict["dict"]["list"])

    def test_list_access(self):
        self.assertEqual(reach("$.list.0", self.test_dict), self.test_dict["list"][0])
        self.assertEqual(reach("$.dict.list.0", self.test_dict), self.test_dict["dict"]["list"][0])
        self.assertEqual(reach("$.0.test", self.test_list), self.test_list[0]["test"])

    def test_key_with_dots(self):
        self.assertEqual(reach("$.dotted.key", self.test_dict), self.test_dict["dotted.key"])
        self.assertEqual(reach("$.dotted.key", self.test_dict, default="default"), self.test_dict["dotted.key"])
        self.assertEqual(
            reach("$.dotted.key", self.test_dict, default_factory=list),
            self.test_dict["dotted.key"]
        )

    def test_invalid_key(self):
        self.assertEqual(reach("$.does.not.exist", self.test_dict), None)
        self.assertEqual(reach("$.does.not.exist", self.test_dict, default="default"), "default")
        self.assertEqual(reach("$.does.not.exist", self.test_dict, default_factory=dict), {})
        self.assertEqual(reach("$.99", self.test_list), None)
        self.assertEqual(reach("$.99", self.test_list, default="default"), "default")
        self.assertEqual(reach("$.99", self.test_list, default_factory=list), [])

    def test_none_and_dollar_key(self):
        self.assertEqual(reach(None, self.test_dict), self.test_dict)
        self.assertEqual(reach(None, self.test_list), self.test_list)
        self.assertEqual(reach("$", self.test_dict), self.test_dict)
        self.assertEqual(reach("$", self.test_list), self.test_list)

    def test_invalid_data(self):
        with self.assertRaises(TypeError, msg="Reach did not raise after getting invalid data input"):
            reach("$.irrelevant", "invalid-input")

    def test_invalid_path(self):
        with self.assertRaises(ValueError, msg="Reach did not raise after getting path with invalid start"):
            reach("dict.test", self.test_dict)
        with self.assertRaises(ValueError, msg="Reach did not raise after getting invalid path"):
            reach("$.", self.test_dict)

    def test_invalid_default(self):
        msg = "Expected Reach to raise when both default and default_factory are specified"
        with self.assertRaises(ValueError, msg=msg):
            reach("$.list.0", self.test_dict, default="default", default_factory=list)
        self.assertRaises(TypeError, reach, "$.list.0", self.test_dict, default_factory="not_a_callable")


class TestOverrideDict(TestCase):

    def setUp(self):
        self.parent: dict[str, Any] = {
            "test": "test",
            "test1": "parent"
        }
        self.child: dict[str, Any] = {
            "test1": "child",
            "test2": "child2"
        }

    def test_override_dict(self):
        new_dict = override_dict(self.parent, self.child)
        self.assertEqual(new_dict, {"test": "test", "test1": "child", "test2": "child2"})
        self.assertIsNot(new_dict, self.parent)
        new_dict = override_dict({}, self.child)
        self.assertEqual(new_dict, self.child)
        self.assertIsNot(new_dict, self.parent)
        new_dict = override_dict(self.parent, {})
        self.assertEqual(new_dict, self.parent)
        self.assertIsNot(new_dict, self.parent)

    def test_invalid_input(self):
        try:
            override_dict(self.parent, "child")
            self.fail("override_dict did not fail when receiving other type than dict as child")
        except AssertionError:
            pass
        try:
            override_dict(["parent"], self.child)
            self.fail("override_dict did not fail when receiving other type than dict as parent")
        except AssertionError:
            pass

    def test_override_dict_deep(self):
        self.parent["deep"] = {
            "constant": True,
            "variable": False
        }
        self.child["deep"] = {
            "variable": True
        }
        new_dict = override_dict(self.parent, self.child)
        self.assertEqual(new_dict, {
            "test": "test",
            "test1": "child",
            "test2": "child2",
            "deep": {
                # NB: deletes the constant key from parent!!
                "variable": True
            }
        })
        self.assertIsNot(new_dict, self.parent)


class TestIsJSONMimetype(TestCase):

    def test_is_json_mimetype(self):
        self.assertTrue(is_json_mimetype("application/json"))
        self.assertTrue(is_json_mimetype("application/vnd.api+json"))
        self.assertFalse(is_json_mimetype("application/pdf"))
        self.assertFalse(is_json_mimetype("text/html"))


@pytest.mark.parametrize("content_type,media_type", [
    ("Text/HTML; Charset=UTF-8", "text/html"),
    (" application/json ", "application/json"),
    ("", "unknown/unknown"),
    (None, "unknown/unknown"),
])
def test_get_media_type(content_type: str | None, media_type: str) -> None:
    assert get_media_type(content_type) == media_type


@pytest.mark.parametrize("content_type", [
    "application/json", "application/json; charset=utf-8", "Application/JSON", "text/json", "application/x-json",
    "text/x-json", "application/problem+json", "application/ld+json", "application/geo+json",
    "application/vnd.api+json", "application/json-patch+json", "application/merge-patch+json",
    "application/x-amz-json-1.1",
    # The legacy pattern application/(.*)json matched NDJSON, so it stays JSON for existing callers
    "application/x-ndjson", "application/ndjson", "application/jsonl", "application/x-jsonlines",
])
def test_is_json_media_type_matches(content_type: str) -> None:
    assert is_json_media_type(content_type) is True


@pytest.mark.parametrize("content_type", [
    "image/svg+xml", "image/json", "application/pdf", "text/html", "application/jsonp", "application/json5",
    "application/javascript", "", None,
])
def test_is_json_media_type_rejects(content_type: str | None) -> None:
    assert is_json_media_type(content_type) is False


@pytest.mark.parametrize("content_type,is_xml", [
    ("application/xml", True), ("text/xml; charset=utf-8", True), ("application/atom+xml", True),
    ("image/svg+xml", True), ("text/html", False), ("application/json", False), (None, False),
])
def test_is_xml_media_type(content_type: str | None, is_xml: bool) -> None:
    assert is_xml_media_type(content_type) is is_xml


@pytest.mark.parametrize("content_type,is_text", [
    ("text/plain", True), ("text/csv", True), ("application/json", True), ("application/xml", True),
    ("application/atom+xml", True), ("application/javascript", True), ("application/x-www-form-urlencoded", True),
    ("application/pdf", False), ("image/png", False), ("application/octet-stream", False),
    ("unknown/unknown", False), (None, False),
])
def test_is_text_media_type(content_type: str | None, is_text: bool) -> None:
    assert is_text_media_type(content_type) is is_text


@pytest.mark.parametrize("content_type,is_ndjson", [
    ("application/x-ndjson", True), ("application/ndjson; charset=utf-8", True), ("application/jsonl", True),
    ("application/x-jsonl", True), ("application/jsonlines", True), ("application/x-jsonlines", True),
    ("text/x-ndjson", True), ("application/json", False), ("application/ld+json", False), (None, False),
])
def test_is_ndjson_media_type(content_type: str | None, is_ndjson: bool) -> None:
    assert is_ndjson_media_type(content_type) is is_ndjson


@pytest.mark.parametrize("data", [
    '{"a": 1}\n{"a": 2}\n',
    '{"a": 1}\n{"a": 2}',
    '{"a": 1}\r\n{"a": 2}\r\n',
    '\n{"a": 1}\n\n  \n{"a": 2}\n\n',
    b'{"a": 1}\n{"a": 2}\n',
    b'\xef\xbb\xbf{"a": 1}\n{"a": 2}\n',
])
def test_loads_ndjson(data: str | bytes) -> None:
    assert loads_ndjson(data) == [{"a": 1}, {"a": 2}]


def test_loads_ndjson_single_record() -> None:
    assert loads_ndjson('{"a": 1}\n') == [{"a": 1}]


def test_loads_ndjson_empty() -> None:
    assert loads_ndjson("") == []
    assert loads_ndjson("\n") == []


def test_loads_ndjson_any_json_value() -> None:
    assert loads_ndjson('[1, 2]\n"text"\n3\nnull\n') == [[1, 2], "text", 3, None]


def test_loads_ndjson_only_splits_on_line_feeds() -> None:
    # A JSON string may hold Unicode line separators, which str.splitlines would split on
    assert loads_ndjson('{"a": "x\u2028y"}\n') == [{"a": "x\u2028y"}]


def test_loads_ndjson_invalid_line() -> None:
    with pytest.raises(json.JSONDecodeError):
        loads_ndjson('{"a": 1}\nnot json\n')
