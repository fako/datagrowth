from uuid import uuid4

from django.db import models

from datagrowth.registry import Tag
from datagrowth.django.fields import TagField


class ResourceStorageModel(models.Model):

    # Non-Django registry fields
    DGRESOURCES: list[Tag] | None = None

    # Identification
    id = models.UUIDField(primary_key=True, default=uuid4)
    hash = models.CharField(max_length=80, help_text="A full sha256 integer representing a specific Signature")
    type = TagField(category="resource")

    # Main fields
    # Explicitly set configuration only. Resources build a ConfigurationType with their own namespaces on load.
    config = models.JSONField(default=dict)
    signature = models.JSONField()
    result = models.JSONField(null=True, blank=True)

    # Helper fields
    status = models.PositiveIntegerField(default=0, db_index=True)
    metadata = models.JSONField(default=dict)
    purge_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(fields=["type", "hash"], name="%(app_label)s_%(class)s_type_hash"),
        ]
