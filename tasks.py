from invoke.collection import Collection

from commands.utils import assert_repo_root_directory
from commands.bundling import bundling_collection
from commands.testing import test_collection
from commands.documentation import docs_collection
from commands.installation import installation_collection


assert_repo_root_directory()


namespace = Collection(
    test_collection,
    docs_collection,
    bundling_collection,
    installation_collection,
)
