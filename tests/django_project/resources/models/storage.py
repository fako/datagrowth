from datagrowth.registry import Tag
from datagrowth.django.resources.models import ResourceStorageModel


class ResourceStorage(ResourceStorageModel):
    DGRESOURCES: list[Tag] | None = [
        Tag(category="resource", value="djangostorageresourcemock"),
    ]
