from datagrowth.resources.pydantic import Resource, Result


class StatusResource(Resource):

    @property
    def success(self) -> bool:
        return self.status == 200


def test_content_returns_media_type() -> None:
    resource = StatusResource(status=200, result=Result(content_type="Text/Plain; charset=utf-8", body="text"))
    assert resource.content == ("text/plain", "text")


def test_content_returns_body() -> None:
    text = StatusResource(status=200, result=Result.from_bytes("text/plain", {}, b"text"))
    assert text.content == ("text/plain", "text")
    binary = StatusResource(status=200, result=Result.from_bytes("application/pdf", {}, b"%PDF\xe2\xe3"))
    assert binary.content == ("application/pdf", b"%PDF\xe2\xe3")


def test_content_returns_errors_without_success() -> None:
    result = Result(content_type="application/json; charset=utf-8", body="{}", errors="not found")
    resource = StatusResource(status=404, result=result)
    assert resource.content == ("application/json", "not found")


def test_content_without_result() -> None:
    assert StatusResource(status=200).content == (None, None)
