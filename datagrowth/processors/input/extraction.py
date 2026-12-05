from datagrowth.configuration import ConfigurationProperty
from datagrowth.processors.input.transform import TransformProcessor


class ExtractProcessor(TransformProcessor):
    """
    Deprecated: use ``TransformProcessor`` instead.

    This processor functions exactly like the ``TransformProcessor``,
    but keeps reading its defaults from the ``extract_processor`` namespace.
    """

    config = ConfigurationProperty(
        storage_attribute="_config",
        defaults=None,  # This will now lookup defaults at package level. Use register_defaults to set defaults.
        private=["_objective"],
        namespace="extract_processor"
    )
