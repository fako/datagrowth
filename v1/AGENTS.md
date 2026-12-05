## Agent instructions

This file describes how agents can use ``datagrowth`` for creating integrations and gather data from external sources.


Secrets and API keys
--------------------

Vendor Resources read their API keys from Datagrowth configuration. Projects don't need their own auth system.

| Vendor | Configuration key | Environment variable |
|---|---|---|
| OpenAI | `openai.api_key` | `DATAGROWTH_OPENAI_API_KEY` |
| Anthropic | `anthropic.api_key` | `DATAGROWTH_ANTHROPIC_API_KEY` |

- Set keys as environment variables. In a Django project a Django setting with the same name works too. Don't put
  real keys in a committed `datagrowth.yml`.
- The variables are read when `datagrowth` is first imported, so set them before the process starts.
- Don't pass keys as Resource inputs, don't override `auth_headers()` to fetch keys from somewhere else, and don't
  call the vendor SDK or a separate HTTP client next to the Resource. A missing key raises `DGHttpNoAuthentication`
  when the Resource prepares its request.
- Keys never end up in storage. `auth_headers()` and `auth_parameters()` go into `HttpAuth` on the signature, which
  is excluded from serialization and from the signature hash. Recorded Resources and snapshots are safe to commit.
- Test runs that replay snapshots still need the variable to be set, because the request gets prepared before
  storage is checked. Any dummy value works, since nothing is sent.

The same pattern applies to integrations for other services:
- Declare the key with a `null` default under the Resource's namespace in the project's `datagrowth.yml`, for
  example `my_vendor: {api_key: null}`. Datagrowth ignores unknown keys, so the declaration is what makes
  `DATAGROWTH_MY_VENDOR_API_KEY` work.
- Read it with `self.config.api_key` in `auth_headers()` or `auth_parameters()`. Raise `DGHttpNoAuthentication`
  when it's missing.


Working on Resources
--------------------

When developing `Resource` integrations, follow this workflow:

1) Live-first development
- Use real-world input and a live dependency first (for example: local Tika, vendor API).
- Keep tests on the normal `Resource.extract(...).close()` path while iterating.
- Do not bypass the public extraction flow unless a test is explicitly about a lower-level helper.

2) Assert contract behavior
- Assert the behavior we care about for the resource contract (status, content shape, key metadata).
- Prefer assertions that describe the boundary contract over implementation details.

3) Snapshot lock-in (boundary isolation)
- After behavior is correct, record snapshots as described under "Snapshots" below.
- In non-snapshot runs, tests should load from snapshots and avoid live calls.
- Snapshot mode is for updating fixtures, not for changing normal assertion intent.

4) Contract change workflow
- If upstream contract changes, record the snapshots again to refresh captured responses.
- Then update the `Resource` implementation/tests to match the new contract.

Guardrails:
- Do not rewrite tests to bypass `Resource.extract()` just to force an error path, unless explicitly requested.
- Do not add `@pytest.mark.snapshots` to tests that are not part of snapshot recording/update workflow.
- Keep snapshot and non-snapshot behavior explicit and aligned with the same public resource flow.

Exception: the Django test client extractor
- Resources using the `django_client` extractor talk to the Django test project in-process.
  That dependency is deterministic and needs no network, so there is no boundary to isolate.
- Test these Resources live: don't record snapshots for them and don't mark their tests with `@pytest.mark.snapshots`.


Snapshots
---------

Snapshots are recorded Resources that tests load instead of making live calls. Datagrowth provides the storage
behavior and expects a few pytest constructs. How a project wraps this in commands (invoke, make, a script, CI) is up
to that project, so check its own setup before running anything.

Environment variables for a recording run:

```
DATAGROWTH_STORAGE_SNAPSHOTS=1    # storage saves into directories.snapshots and Resources run close_snapshot
DATAGROWTH_STORAGE_ALLOW_LOAD=0   # never load stored Resources, so every extraction goes live
DATAGROWTH_STORAGE_ALLOW_SAVE=1   # close() saves the result
```

- Set them in the environment of the test process, before `datagrowth` gets imported. The configuration is built at
  import time, so setting them from inside a test or fixture has no effect.
- Environment variables take priority over `datagrowth.yml` and Django settings.

Configuration for normal test runs, in the `storage` section of the project's `datagrowth.yml` for tests:
- `allow_save: false`, so tests only load what was recorded and never write.
- `directories.data` and `directories.snapshots` point to the same directory. Recording writes to `snapshots`, but
  normal runs load from `data`. Relative paths resolve against the working directory of the test process.

pytest constructs:
- Mark tests that take part in recording with `@pytest.mark.snapshots`, and only those.
- Register the marker in the project's pytest configuration (`markers = snapshots: ...`) if the project hasn't yet.
- Record with the environment variables above and `-m snapshots`, so only marked tests run live.
- Inside a snapshot test, call `extract()` and `close()` first. Then call `pytest.skip(...)` when
  `resource.storage.config.snapshots` is true, and only then assert. Assertions apply to normal runs, which load
  the recorded data.

Where snapshots end up:
- The storage class of the Resource (its `STORAGE`) decides. A Resource never switches to another storage for
  snapshots.
- `FileSystemStorage` writes `<snapshots directory>/<type>/<hash>/data.json`. A Resource can override
  `close_snapshot(storage)` to write extra, human-readable files next to it through `storage.write(...)`.
- With `DjangoStorage` the snapshot is a database row, kept as a Django fixture. See "Django and Datagrowth".
- Snapshots are found by signature hash. Inputs must produce the same signature on every machine and every run, so
  don't put timestamps, random values or machine-specific absolute paths in them.
- Commit recorded snapshots together with the tests that use them. When re-recording changes a hash, delete the
  snapshot that's no longer used.


Processors
----------

`TransformProcessor` turns the content of a Resource into a list of dicts, as described by an objective.

```python
from datagrowth.processors import TransformProcessor

processor = TransformProcessor({
    "objective": {"@": "$.records", "#source": "$.source", "id": "$.id", "title": "$.title"}
})
documents = list(processor.transform_resource(resource))
```

- `"@"` selects the elements to transform. Keys starting with `#` get read from the whole input and are added to
  every result without the `#`. All other keys get read from each element.
- For JSON, values are paths as understood by `datagrowth.utils.data.reach` (`$.records.0.id`), or a callable that
  takes the element. For HTML and XML, use a callable that takes `(soup, el)` (BeautifulSoup objects). String values
  for HTML and XML get evaluated with `eval`: don't write new ones.
- `transform(media_type, data)` and `transform_resource(resource)` return generators. A media type without a
  matching method (`text/html` → `text_html`) raises `TypeError`, and an `"@"` that finds nothing raises
  `DGNoContent`. Support other media types by subclassing and adding a method like `application_pdf`.
- Defaults are in the `transform_processor` namespace. With `extract_from_object_values: true`, an `"@"` that
  returns a dict gets its values transformed.
- Use processor classes directly. Names like `"TransformProcessor.transform_resource"` given to
  `ProcessorFactory` or `Processor.create_processor` only resolve in Django projects that installed
  `DatagrowthConfig`, which registers the processors at startup.


Django and Datagrowth
---------------------

### Installation

- `datagrowth.django` needs `Django>=5.2`. The bundle's `requirements.txt` doesn't include Django: add it to the
  project's own requirements. Without it, importing `datagrowth.django` raises an `ImportError` that says so.
- Add `"datagrowth.django.apps.DatagrowthConfig"` to `INSTALLED_APPS`. At startup it registers `DjangoStorage` with
  the project's storage models, and the processors.

### DjangoStorage

`DjangoStorage` stores Resources as database rows instead of `data.json` files. A Resource opts in through its
`STORAGE`, and the project decides which table stores which Resource types:

```python
from typing import ClassVar

from datagrowth.registry import Tag
from datagrowth.django.resources.models import ResourceStorageModel
from datagrowth.vendors.apache import PdfContentResource


class DjangoPdfContentResource(PdfContentResource):
    STORAGE: ClassVar[Tag | None] = Tag(category="storage", value="django")


class ApacheResourceStorage(ResourceStorageModel):
    DGRESOURCES: list[Tag] | None = [
        Tag(category="resource", value="djangopdfcontentresource"),  # the lowercased class name
    ]
```

- Run `makemigrations` and `migrate` for the app with the storage model.
- Saving or loading a Resource type that no storage model lists raises `ImproperlyConfigured`. A type that two
  storage models list raises it at startup.
- There's one row per signature. Closing a Resource again updates its row. `allow_save`, `allow_load`, `snapshots`
  and the other settings of the `storage` section apply as they do for `FileSystemStorage`.
- Files from `storage.write(...)` go to Django's default file storage (`MEDIA_ROOT` by default), under
  `[directories.project/]<app label>/<type>/<hash>/`. `directories.project` has to be a relative path. Tmp files
  stay on local disk in `directories.tmp`.
- Deleting rows deletes their files once the transaction commits, `QuerySet.delete()` included. Raw SQL and
  `TRUNCATE` don't. Datagrowth never deletes rows itself: purging (`purge_at`) is up to the project.

Templates, such as prompts, render through the engines in `TEMPLATES`. Both Django engines escape HTML by default,
which turns `'` into `&#x27;` and `&` into `&amp;` in a prompt. Add an engine without autoescaping and select it with
`storage.template_engine` in `datagrowth.yml`:

```python
TEMPLATES = [
    # ... the project's own engines
    {
        "NAME": "prompts",
        "BACKEND": "django.template.backends.jinja2.Jinja2",
        "DIRS": [BASE_DIR / "prompts"],
        "OPTIONS": {"autoescape": False},
    },
]
```

```yaml
storage:
  template_engine: prompts
```

### Testing with DjangoStorage

The snapshot of a `DjangoStorage` Resource is its row. The test database starts empty, so `StorageFixturesMixin`
keeps rows as Django fixtures:

```python
from pathlib import Path

import pytest
from django.test import TestCase

from datagrowth.django.resources.testing import StorageFixturesMixin


class TestDjangoPdfContentResource(StorageFixturesMixin, TestCase):

    storage_fixtures = {"resources/apache-storage.json": ApacheResourceStorage}

    @pytest.mark.snapshots
    def test_extract(self) -> None:
        resource = DjangoPdfContentResource().extract(mode="structure", file=Path("data/test.pdf"))
        resource.close()
        if resource.storage is not None and resource.storage.config.snapshots:
            pytest.skip("Snapshots mode enabled: assertions disabled for snapshot recording.")
        self.assertEqual(resource.status, 200)
```

- Fixture files live in the `fixtures` directory of the storage model's app, here
  `<app>/fixtures/resources/apache-storage.json`. Commit them with the tests.
- Normal runs load the fixtures before the tests, so `extract()` loads from the database. A missing fixture raises
  `FileNotFoundError`.
- Recording uses the environment variables and `-m snapshots` from "Snapshots". Nothing gets loaded, and after each
  test the rows of every listed model get merged into the fixture file. Several tests can record into one file.
- Files that `close_snapshot` writes go to the default file storage like any other `storage.write(...)`, not into
  the fixture.
- A test that changes a loaded Resource and wants to save it in a normal run enables saving on that Resource only:
  `resource.storage.config.update({"allow_save": True})`.


Making changes
--------------

It's not a good idea to edit the datagrowth module or anything inside it, because this module is managed from outside your sandbox. So when Datagrowth gets an update your changes will be lost. Ask whether you can edit Datagrowth when the situation seems to require it. When you get permission keep track of the changes inside ``datagrowth/version.py``, where you can create a "changelog" comment of edits that were necessary. Those changes can then be brought upstream. As long as there are local changes mark this inside the ``VERSION`` value by appending a logical release tag.
