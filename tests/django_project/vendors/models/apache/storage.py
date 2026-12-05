from datagrowth.registry import Tag
from datagrowth.django.resources.models import ResourceStorageModel


class ApacheResourceStorage(ResourceStorageModel):
    DGRESOURCES: list[Tag] | None = [
        Tag(category="resource", value="djangopdfcontentresource"),
    ]
