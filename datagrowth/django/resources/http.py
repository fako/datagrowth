from typing import ClassVar

from datagrowth.registry import Tag
from datagrowth.resources.http.pydantic import HttpResource


# This class is here for a convenience and example mostly.
# It's likely that real applications will set STORAGE attribute directly as composition,
# instead of inheriting from this class.
class DjangoHttpResource(HttpResource):
    STORAGE: ClassVar[Tag | None] = Tag(category="storage", value="django")
