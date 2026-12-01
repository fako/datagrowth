# Plan: processors in the bundle (1.1.1) and DjangoStorage (package 0.23.2, bundle 1.2.0)

## Open questions

None at the moment. Decisions so far:

- The processors release is bundle **1.1.1**, because 1.1.0 is already built.
- Directory and filename validation gets **duplicated** in `DjangoStorage` for now. How to share it gets decided once
  the duplication is visible.
- Nothing registers processors in the bundle for now. Registration happens through a `processors.py` in a Django app
  (`DatagrowthConfig.load_processors`). Registering on import is not a pattern to copy.
- `ResourceStorageModel.config` is a plain `JSONField`. Loading builds a `ConfigurationType`.
- The shipped `DatagrowthResourcesConfig` registers `DjangoStorage` in the bundle, and later in the library too.
- `created_at` and `modified_at` are on the model for the admin.
- Purging is up to the project. Datagrowth never purges anything, but deleting a storage row also deletes its files.

---

## Status

The WIP is committed as `14ee4cb7` ("Add initial code structure and plan for DjangoStorage"). On top of that, the
working tree has these changes, which belong in the same commit:

- `ResourceStorageModel`: a unique constraint on `(type, hash)`, `config` as `JSONField(default=dict)`, and
  `created_at`/`modified_at`. Migration `vendors/0002` is regenerated. It also contains an `AlterModelOptions` for
  `LegacyTikaPdfResource`, which is existing drift and harmless.
- `datagrowth/django/resources/__init__.py` is a plain, empty package. Models are imported from
  `datagrowth.django.resources.models`, so nothing defines a model while apps are still loading.

`manage.py check`, `flake8 .` and the Django test suite (365 passed) are green.

**On lazy loaders in general:** only use them as a temporary fix for circular imports, not as a design goal. Loading
Django is fine in projects that installed it, whether that happens through Datagrowth or through project code.

---

## 1. Bundle 1.1.1: processors in the bundle

Without processors, code that uses them only runs against the library, so swapping the bundle and the library isn't
plug-and-play. This release is bundle-only, like release A in `releases-q4-2026.md`: no package version bump and no
PyPI upload.

### What gets bundled

- `processors/base.py` (`Processor`, `ProcessorFactory`).
- `processors/input/transform.py` (`TransformProcessor`).
- Not `extraction.py`, `growth.py`, `seeding.py`, `iterators.py` or `processors/resources/`. Those depend on Django
  models, Celery or legacy Resources.
- `datagrowth.yml` already has the `transform_processor` defaults, and `protocols.py` (`ProcessorProtocol`) is
  bundled already.
- No registration: in the bundle, processors are used as classes (`TransformProcessor(config)`). Lookups by name
  (`"TransformProcessor.transform_resource"` through `ProcessorFactory` or `Processor.create_processor`) only resolve
  once something registered the processor. Today that's `DatagrowthConfig.load_processors`, which reads
  `processors.py` modules in Django apps. Document this in `v1/AGENTS.md`.

### Swap `extraction.py` and `transform.py`

- `TransformProcessor` gets the implementation in `transform.py`, inherits from `Processor`, and keeps the
  `transform_processor` namespace.
- `ExtractProcessor` in `extraction.py` becomes a deprecated subclass of `TransformProcessor` that keeps its
  `extract_processor` namespace. Both namespaces have defaults in `datagrowth.yml`.
- All methods stay on `TransformProcessor` (`transform`, `transform_resource`, `pass_resource_through`, and the
  `extract*` aliases), so library users see no change. The default `growth_processor.extractor`
  (`"ExtractProcessor.extract_from_resource"`) keeps working in the library.
- `transform.py` imports `reach` and `is_json_media_type` from `datagrowth.utils.data`. `v1/utils/__init__.py` is
  empty, so `from datagrowth.utils import reach, is_json_mimetype` (the current import in `extraction.py`) fails in
  the bundle. `is_json_mimetype` is deprecated anyway.

### Type checking

`pyproject.toml` excludes `datagrowth/processors`, so basedpyright skips these files silently. Checked with the same
settings (`standard`, missing imports off) and no exclusion, there are 6 errors:

| Location | Error |
|---|---|
| `base.py:50` | `processor_class(config=config)`: `ProcessorProtocol` has no `__init__` with a `config` parameter. |
| `base.py:86` (3 errors) | `self.processor` can be `None` (a failed lookup by name); `Processor` doesn't match `ProcessorProtocol` because `config` accepts `dict` on `Processor` but not on the protocol; and the same missing `__init__`. |
| `extraction.py:175` (2 errors) | `elements` may be `None` in `_extract_soup` when the `@` objective returns nothing. |

Fixes:
- `ProcessorProtocol` gets `def __init__(self, config: ConfigurationType | dict[str, Any]) -> None`, and `config`
  gets the same type on the protocol and on `Processor`.
- `ProcessorFactory` raises a clear error when a processor name doesn't resolve, instead of storing `None`.
- `_extract_soup` handles an empty `@` result (an empty list, or `DGNoContent` like the JSON path does).
- `transform.py` gets type hints, since it's effectively new code.
- Replace the `datagrowth/processors` exclusion in `pyproject.toml` with the files that are still legacy, so
  `base.py` and `transform.py` stay checked from now on.

### Bundle and tests

- Manifest includes `processors/base.py` and `processors/input/transform.py`. The glue `v1/processors/__init__.py`
  and `v1/processors/input/__init__.py` import from those modules directly, without lazy loaders.
- `TransformProcessor` tests that don't need Django move from `tests/django_project/processors/tests/` to the
  library suite (`tests/processors/`), so the bundle's code is tested without Django.
- Release: `bundle_version` → 1.1.1, a `v1/CHANGELOG.md` entry, processors usage in `v1/AGENTS.md`, the smoke test
  with only `v1/requirements.txt` (import and run `TransformProcessor` on a JSON Resource), tarball, and a
  bundle-only tag.

---

## 2. DjangoStorage overview

`DjangoStorage` is a second implementation of `ResourceStorageProtocol`, next to `FileSystemStorage`. Resources are
stored as rows of a project-defined `ResourceStorageModel`. Signature files go to the media storage
(`default_storage`), templates go through Django's configured template engines, and tmp files stay on local disk.
A Resource opts in through composition:

```python
class DjangoPdfContentResource(PdfContentResource):
    STORAGE: ClassVar[Tag | None] = Tag(category="storage", value="django")
```

A project decides which table stores which Resources. Resource types use the default name, which is the lowercased
class name:

```python
class ApacheResourceStorage(ResourceStorageModel):
    DGRESOURCES: list[Tag] | None = [
        Tag(category="resource", value="djangopdfcontentresource"),
    ]
```

When Django is ready, Datagrowth collects all concrete `ResourceStorageModel` subclasses, builds the
`resource tag → model` mapping from their `DGRESOURCES`, and registers `DjangoStorage` with it (§5).

Once a Resource picks a storage class, that class handles everything, snapshots included.

---

## 3. `ResourceStorageModel` (`datagrowth/django/resources/models.py`)

The model is done.

- **One row per `(type, hash)`**, enforced by the unique constraint. That's the same rule as `FileSystemStorage`,
  which overwrites `<type>/<hash>/data.json`. The constraint also serves as the lookup index.
- **Mapping between Resource and row:** save uses `resource.model_dump(mode="json")` for `config`, `signature`,
  `result`, `status`, `metadata` and `purge_at`, plus `type=resource.type` and `hash=str(signature.hash)`. Load calls
  `load_as.model_validate({...})` with the same keys plus `id` and `type`. It's the database version of
  `model_validate_json(data.json)`.
- **`config` is plain JSON.** It holds only the explicitly set values. `Resource.normalize_config` turns the dict into
  a `ConfigurationType` with the Resource's own namespaces when it's loaded. A `ConfigurationField` would have used
  `global`, because one table holds several Resource types with different namespaces.
- `created_at` and `modified_at` are for the admin. They don't map to Resource fields.
- The signature dump doesn't include `HttpAuth`, so no credentials end up in the table.
- **Purging is up to the project.** `purge_at` is stored but Datagrowth never acts on it. Deleting a row also deletes
  its files (§4).

---

## 4. `DjangoStorage` (`datagrowth/django/resources/storage.py`)

```python
class DjangoStorage:

    tag = Tag(category="storage", value="django")
    config = ConfigurationProperty(namespace="storage")

    def __init__(self, config: ConfigurationType,
                 models: dict[Tag, type[ResourceStorageModel]] | None = None) -> None:
        ...
```

`DjangoStorage` doesn't depend on `FileSystemStorage`. Where it needs the same logic (resolving `directories.tmp`,
validating filenames, reading UTF-8 or bytes), it gets its own copy for now. Once both copies exist, it's decided
where the shared code goes.

### Configuration

- **It shares the `storage` namespace with `FileSystemStorage`**, so `allow_read/write/save/load`, `snapshots`,
  `directories.tmp` and the `DATAGROWTH_STORAGE_*` environment variables work unchanged.
- **`directories.project`** gives the project's prefix inside the media storage. It's declared in
  `datagrowth.yml` (`null`) and nothing reads it yet, so it's free to use. It must be relative here: the parts get
  joined with `/` into a storage name, and an absolute value (`"/"` as first part) raises `ImproperlyConfigured`.
  The default stays `null`, which means no prefix.
- **`template_engine: null`**: a new key in the `storage` section. It's the name of a `TEMPLATES` entry, and `null`
  uses Django's normal search across all engines. `FileSystemStorage` ignores it.
- **Model mapping as tag configuration.** The registry stores classes as dotted paths and builds a storage with
  `storage_cls(config=config)` only (`Registry.get_storage`), so it can't hand over model classes. Instead,
  `register_storage` gets the per-tag config
  `{"models": {"resource:djangopdfcontentresource": "vendors.ApacheResourceStorage"}}`, and `get_storage` merges it
  into every new instance's config.
- `DjangoStorage` resolves those labels into `dict[Tag, type[ResourceStorageModel]]` with `apps.get_model` the first
  time it needs them, so creating a Resource at module level still works. The `models` argument allows injecting the
  mapping directly in tests.
- `get_model(tag)` raises `ImproperlyConfigured("No ResourceStorageModel lists resource:x in DGRESOURCES")` for
  unmapped types. Load derives the tag from `Tag(category="resource", value=signature.type)`. A signature without a
  type raises `ValueError`.

### Methods

| Method | Behavior |
|---|---|
| `save(resource)` | Checks `allow_save`, then `update_or_create(type=..., hash=..., defaults=fields, create_defaults={"id": resource.id, **fields})` (Django ≥ 5.0). An existing row keeps its id, so a loaded Resource that gets closed again updates its own row. Returns the signature. |
| `load(signature, load_as)` | Checks `allow_load`. Filters on `type` + `hash`, returns `None` on a miss, and otherwise `load_as.model_validate(...)`. |
| `read` / `write` | Go through `default_storage`, so into the media folder (`MEDIA_ROOT` with the default backend). The name is `[{directories.project}/]{app_label}/{signature.type}/{signature.hash}/{filename}`, where `app_label` belongs to the storage model of the Resource type. Filenames are validated like in `FileSystemStorage`. `write` deletes an existing name first, because `Storage.save` renames on a collision. It returns `Path(name)`, which is a storage name and not a local path. The protocol says `Path`, and only `close_snapshot` code uses the return value. |
| `read_tmp` / `write_tmp` | Local disk in `directories.tmp`, with the same behavior as `FileSystemStorage`. That's faster, and it's required: `HttpTikaResource.data` turns the result of `write_tmp` into a `file://` locator, which `Resource._resolve_locator` reads with `Path.read_bytes()`. |
| `render_template` | `django.template.loader.get_template(template, using=template_engine).render(context)`. `TemplateDoesNotExist` becomes `DGTemplateNotFound`, and `TemplateSyntaxError` becomes `DGTemplateRenderError`. |

### Deleting rows deletes files

- A `post_delete` receiver removes everything under the row's directory in `default_storage`:
  `[{directories.project}/]{app_label}/{type}/{hash}/`. `Storage` has no recursive delete, so it lists the files with
  `default_storage.listdir()` and deletes them one by one. The default `FileSystemStorage` backend and the common
  cloud backends implement `listdir`.
- The deletion runs in `transaction.on_commit`, so a rolled-back delete keeps its files.
- `register_storage_models()` connects the receiver for each concrete storage model, with a `dispatch_uid` so it
  connects only once.
- `QuerySet.delete()` sends `post_delete` for every row once a receiver is connected, so bulk deletes are covered.
  Raw SQL and `TRUNCATE` aren't. Document that.
- Tmp files aren't part of a row and stay where they are.
- The legacy `file_resource_delete_handler` (`datagrowth/resources/http/files.py`) does the same for legacy file
  Resources.

### Snapshots

Snapshots work with `DjangoStorage` without any snapshot-specific code in the storage. Recording is controlled from
outside through the storage config (the `DATAGROWTH_STORAGE_*` environment variables). With `snapshots` on,
`Resource.close` saves the row as always and then calls `close_snapshot(storage)`. Its extra files go through
`write`, so they end up in the media storage. §7 covers how recorded rows survive between test runs.

### Templates and autoescaping

- Projects decide on the engine through `TEMPLATES` (Django templates or the Jinja2 backend), and template lookup
  follows `DIRS`/`APP_DIRS`. The Datagrowth registry's `templates` directories don't apply here.
- **Autoescaping:** both of Django's template backends autoescape HTML by default. `PromptResource` renders prompts
  through `render_template`, so a prompt would get `'` turned into `&#x27;` and `&` into `&amp;`. Prompts need a
  dedicated engine with `"OPTIONS": {"autoescape": False}`, selected through `storage.template_engine`.
- Document this where people and agents will find it: in the `DjangoStorage` class docstring, in the
  `render_template` docstring, and in the `DjangoStorage` section of `v1/AGENTS.md`. The test project gets such an
  engine too.
- Existing prompt templates are written for Jinja. Projects that use the Django template language for other things
  add a Jinja2 backend for prompts instead of rewriting their templates.

---

## 5. Registration

```python
def register_storage_models() -> dict[Tag, type[ResourceStorageModel]]:
    ...
```

- It iterates `apps.get_models()`, keeps the concrete subclasses of `ResourceStorageModel`, and builds the mapping
  from `DGRESOURCES`. A tag that two models list raises `ImproperlyConfigured` naming both models. Then it calls
  `DATAGROWTH_REGISTRY.register_storage(DjangoStorage.tag, DjangoStorage, config={"models": ...})` and connects the
  delete receivers (§4). Registering again overwrites the previous registration, so the function is idempotent.
- Keep the mapping builder a pure function of a list of models (`get_storage_models(models)`) so duplicates can be
  tested without extra database tables.
- **`DatagrowthResourcesConfig`** in `datagrowth/django/resources/apps.py` (name `datagrowth.django.resources`, label
  `datagrowth_resources`) calls the function in `ready()`. Bundle projects add it to `INSTALLED_APPS`. Later the
  library uses it the same way.
- **Library for now:** `DatagrowthConfig.ready()` gets a `load_storages()` step that calls the same function, so
  library projects don't need a second app yet.
- The module doesn't register anything on import.

---

## 6. Bundle layout and packaging

### Layout

`datagrowth/django/resources/` in the library maps one-to-one onto `v1/django/resources/` in the bundle, so imports
work unchanged in both trees.

```yaml
includes:
  - "django/registry/fields.py"
  - "django/resources/*"
```

- `models.py` imports `TagField` from `datagrowth.django.fields`, which re-exports `TagField` and
  `ConfigurationField`. Either import `TagField` from `datagrowth.django.registry.fields` in `models.py`, or also
  bundle `django/fields.py` and `django/configuration/field.py`. The first option is smaller.
- `django/resources/*` also brings `extractors.py` (the Django test-client extractor), `http.py`
  (`DjangoHttpResource`), `apps.py` and `testing.py`.
- Migrations record `datagrowth.django.registry.fields.TagField`. That path is the same in the library and the
  bundle, so projects can switch between them without editing migrations.
- Glue `__init__.py` files are maintained by hand in `v1/` (includes skip `__init__.py`): `django/`,
  `django/registry/` and `django/resources/`. They're plain packages, without lazy exports or import guards. Without
  Django installed, importing `datagrowth.django` fails with Python's own `No module named 'django'`.
- `v1/configuration/__init__.py` keeps its legacy `try: from datagrowth.django.fields import ConfigurationField`.
  Once `v1/django/` exists, that may load Django whenever a project has it installed, which is fine.

### `datagrowth[django]`

How extras work: in `pip install "celery[redis]"`, `redis` is a named list of additional requirements in the package
metadata (`[project.optional-dependencies]`). pip installs the base `dependencies` plus that list. Extras can only
add: an extra can't be on by default, and it can't make a plain `pip install datagrowth` skip a base dependency. The
breaking moment comes later, when Django moves out of `dependencies`. Declaring the extra now lets users switch
before that matters. Quote it in shells (`pip install "datagrowth[django]"`), because zsh treats `[...]` as a glob.

- `pyproject.toml`:

  ```toml
  [project.optional-dependencies]
  django = ["Django>=5.2"]
  ```

  Django stays in `dependencies` for 0.x, so for now `datagrowth` and `datagrowth[django]` install the same thing.
- `README.md` installation instructions for Django users: `pip install "datagrowth[django]"`.
- tox and local development install `-e ".[django]"`, so the extra gets exercised.
- **Bundle:** no extra requirements file. `v1/requirements.txt` stays free of Django. `v1/AGENTS.md` and
  `v1/CHANGELOG.md` say that `datagrowth.django` needs `Django>=5.2`.

---

## 7. Snapshots live in the database

The snapshot of a `DjangoStorage` Resource is its `ResourceStorageModel` row. The test database is recreated on
every run, so recorded rows are kept as Django fixtures. That's what the legacy test already does with
`apache-resources.json`, but now the fixture gets recorded instead of written by hand.

`StorageFixturesMixin` (`datagrowth/django/resources/testing.py`, bundled along with the rest):

```python
class TestDjangoPdfContentResource(StorageFixturesMixin, TestCase):
    storage_fixtures = {"resources/apache-storage.json": ApacheResourceStorage}
```

- **Normal runs:** load the fixtures with `loaddata`. Labels with a subdirectory resolve against the app's
  `fixtures/` directories. Then `extract()` runs the normal `DjangoStorage.load` path, without live calls.
- **Recording** (`invoke test.django --snapshots`): skip loading. `extract()` calls Tika live, and `close()` saves
  the row through `DjangoStorage` as always. In `tearDown`, which still runs inside the test's transaction, serialize
  the rows of each listed model and merge them into the fixture file by primary key. That way several tests can
  record into one file. The file is written to the `fixtures/` directory of the model's app.
- The mixin only exports database rows. Storage behavior stays the same in both modes.

---

## 8. Tests

### `tests/django_project/vendors/apache/test_pdf.py`

`TestDjangoPdfContentResource(StorageFixturesMixin, TestCase)` mirrors `test_legacy.py`:

1. **`test_extract_with_semantics`** (`@pytest.mark.snapshots`, part of the recording workflow):
   - `structure = DjangoPdfContentResource().extract(mode="structure", file=Path("data/media/test.pdf"))`, then
     `structure.close()`.
   - `semantics = structure.next()`, which is the replacement for `create_next_request`. Assert it's not `None`, then
     `semantics = semantics.extract()` and `semantics.close()`.
   - In snapshot mode, skip after the closes (the pattern from `tests/vendors/apache/test_pdf_resource.py`).
   - Assertions: `structure.id` and `semantics.id` equal the UUIDs in the fixture, which proves both came from the
     database (the legacy test asserted ids 1 and 2). Also: status 200, `X-Tika-PDFextractMarkedContent` is `"true"`
     only on semantics, `metadata["pdf_id"]` is set, and the `X-TIKA:content` values differ.
   - The relative file path keeps the hash independent of where the repo is checked out. `test.django` runs from
     `tests/django_project`.
2. **`test_update_persists`** (not a snapshot test) replaces `inject_alternative_content` + `refresh_from_db`:
   - Extract the structure, put the content in `metadata["alternative_content"]`, set `allow_save` on that Resource's
     own storage config, and `close()`.
   - Assert there's still one row for `(type, hash)` with the same id, and that a fresh `extract()` returns the
     updated metadata.

### `tests/django_project/resources/tests/pydantic/test_django_storage.py`

Storage contract tests. They don't need Tika and aren't snapshot tests.

- Registration: `get_storage("storage:django")` resolves `djangopdfcontentresource` to `ApacheResourceStorage`, and
  `get_storage_models` raises for a duplicate tag.
- An unmapped resource type raises `ImproperlyConfigured`.
- Save/load round trip for a binary Result (`body_encoding="base64"`) and for `result=None`. The loaded config is a
  `ConfigurationType` with the Resource's namespaces.
- Saving twice with the same signature leaves one row and keeps its id.
- `allow_save` / `allow_load` false raise `PermissionError`.
- `read`/`write` through `default_storage` with `override_settings(STORAGES=...)` pointing at a tmp directory:
  - The name includes `app_label`, and the `directories.project` prefix when it's set.
  - An absolute `directories.project` raises.
  - Overwriting keeps the same name.
  - `data.json`, nested and absolute filenames are rejected.
- Deleting a row removes its files after commit (`TestCase.captureOnCommitCallbacks(execute=True)`), also through
  `QuerySet.delete()`, and leaves the files of other rows alone.
- `write_tmp` returns a local path that exists, and `read_tmp` reads it back.
- `render_template` through the prompt engine of the test project: it renders without autoescaping, and a missing
  template raises `DGTemplateNotFound`.

---

## 9. Implementation order

1. **Bundle 1.1.1 with processors (§1).** Swap `extraction.py` and `transform.py`, fix the type errors, narrow the
   pyright exclusion, move the tests, the manifest and glue, and release the bundle.
2. **`storage.py` (§4):** `DjangoStorage` with its own copies of the validators, `get_storage_models`,
   `register_storage_models`, the delete receiver, and the docstrings about autoescaping. Add `template_engine` to
   `datagrowth.yml`.
3. **Registration (§5):** `apps.py` with `DatagrowthResourcesConfig`, and `DatagrowthConfig.load_storages`.
4. **Testing support (§7):** `testing.py` (`StorageFixturesMixin`), and the prompt template engine in the test
   project's `TEMPLATES`.
5. **Tests (§8):** `test_pdf.py` live against local Tika, then `invoke test.django --snapshots` to record
   `vendors/fixtures/resources/apache-storage.json`, then the contract tests.
6. **Packaging (§6):** the extra, the README, tox, the manifest includes, and the `v1/django/**/__init__.py` glue.
   Then `invoke bundle.clean && invoke bundle.build`.
7. `flake8 .` and `invoke test.run`.
8. Afterwards: look at the duplicated validation in both storages and decide where shared code goes.

---

## 10. Release: 0.23.2 / 1.2.0

1. `datagrowth/version.py` → `0.23.2`, `bundle_version` → `1.2.0`, rebuild.
2. Root `CHANGELOG.md`: `DjangoStorage` and `ResourceStorageModel`, and the `datagrowth[django]` extra.
3. `v1/CHANGELOG.md` gets a `1.2.0 (datagrowth 0.23.2)` entry: `datagrowth.django.resources`, the Django requirement
   for that package, and the `INSTALLED_APPS` entry.
4. `v1/AGENTS.md`: how to use `DjangoStorage`.
   - Define a storage model with `DGRESOURCES`, set `STORAGE`, and run migrations.
   - Add `DatagrowthResourcesConfig` to `INSTALLED_APPS`.
   - Configure a prompt template engine without autoescaping.
   - Purging rows is up to the project, and deleting rows removes their files.
   - Use `StorageFixturesMixin` in tests.
5. Two smoke tests in clean virtualenvs:
   - Only `requirements.txt`: `import datagrowth.resources`, `datagrowth.processors` and `datagrowth.vendors.apache`
     work.
   - Plus `Django>=5.2` with minimal settings: a `ResourceStorageModel` subclass migrates, a save/load round trip
     works, and deleting the row removes its files.
6. `tox` green, upload, tarball, tag `v0.23.2`.
