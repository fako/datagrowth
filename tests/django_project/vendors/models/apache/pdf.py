from typing import ClassVar

from datagrowth.registry import Tag
from datagrowth.vendors.apache import PdfContentResource


class DjangoPdfContentResource(PdfContentResource):
    STORAGE: ClassVar[Tag | None] = Tag(category="storage", value="django")
