from uuid import uuid4

from django.db import models

from datagrowth.registry import Tag
from datagrowth.django.fields import ConfigurationField, TagField


class ResourceStorageModel(models.Model):

    # Non-Django registry fields
    DGRESOURCES: list[Tag] | None = None

    # Identification
    id = models.UUIDField(primary_key=True, default=uuid4)
    hash = models.CharField(max_length=80, help_text="A full sha256 integer representing a specific Signature")
    type = TagField(category="resource")

    # Main fields
    config = ConfigurationField()
    signature = models.JSONField()
    result = models.JSONField(null=True, blank=True)

    # Helper fields
    status = models.PositiveIntegerField(default=0, db_index=True)
    metadata = models.JSONField(default=dict)
    purge_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        abstract = True
