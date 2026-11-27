# Release plan: bundles 1.0.3, 1.0.4 and 1.1.0

Releases so far bump three files together (see commit `132dd902`): `datagrowth/version.py` (PyPI package),
`v1/manifest.yml` (`version.bundle_version`) and `v1/version.py` (written by `invoke bundle.build`). The bundle and
package versions can move independently, because `bundle_version` is set separately in the manifest.

Bundles 1.0.3 and 1.0.4 together make up **one** library bump: package 0.22.3. Release A only publishes the bundle
tarball. The PyPI upload and the `v0.22.3` tag come with release B.

| Release | Package | Bundle | Content | Breaking |
|---|---|---|---|---|
| A | 0.22.3 (not uploaded yet) | 1.0.3 | Green CI, complete bundle requirements, bundle `CHANGELOG.md` and `AGENTS.md` | No |
| (between) | | | Dependency updates, possible once A is green | No |
| B | 0.22.3 (uploaded) | 1.0.4 | Anthropic vendor, cleaned up under supervision | No |
| C | 0.23.0 | 1.1.0 | `get_body` and binary-safe Results, `media_type` naming, NDJSON parsing | Yes |

Changelogs:

- **`CHANGELOG.md`** (repo root) stays per minor version of the package. A gets no entry (it only fixes tests and
  packaging), B adds Anthropic to the existing **v0.22** section, and C opens a **v0.23** section.
- **`v1/CHANGELOG.md`** (new) lists every bundle release with the package version it ships with. `clean_bundle`
  (`commands/bundling.py:142`) keeps every `*.md` file under `v1/`, so files that exist only in the bundle survive
  rebuilds. The `distribute.md` tarball includes them.

---

## Bundle-only documentation: `v1/CHANGELOG.md` and the agent file

The bundle gets unzipped into projects as `datagrowth/`, so files in `v1/` are what a project and its coding agents
see. Both files are added in release A and updated in every later bundle release.

### `v1/CHANGELOG.md`

- Starts with a backfill from git history: 1.0.0 (0.22.0, `abd414ef`), 1.0.1 (0.22.1), 1.0.2 (0.22.2, including
  `d78f656d` "Fix session module bundling").
- Each entry has a header like `1.0.3 (datagrowth 0.22.3)`. Both 1.0.3 and 1.0.4 pair with 0.22.3. An entry only
  lists what affects bundle users, i.e. modules in the manifest and the bundle `requirements.txt`. Django-only changes
  stay in the root changelog.

### `v1/AGENTS.md`

`AGENTS.md` is the shared convention that several coding agents look for. As far as I know Claude Code doesn't pick it
up by itself, but it reads `CLAUDE.md` files and follows `@path` imports. So the top of `AGENTS.md` should tell projects
to add `@datagrowth/AGENTS.md` to their own `CLAUDE.md`.

**Contents** should be short and imperative, because agents load it into context on every session:

- What the bundle is: a subset of Datagrowth v1 imported as top-level `datagrowth`. It gets replaced on upgrade, so
  never edit files inside it, and its dependencies are in `datagrowth/requirements.txt`.
- Configuration: `datagrowth.yml` defaults, `register_defaults`, `DATAGROWTH_*` environment variables, namespaces.
- The Resource lifecycle: `extract(...)` returns a Resource (always use the return value), `close()` persists it,
  `success`, and `mt, data = resource.content` (from 1.1.0; before that it's `ct`).
- Writing an `HttpResource`: `URI_TEMPLATE`, `PARAMETERS`, `INPUTS_VALIDATOR`, `METHOD`, `handle_errors`, `next`.
- `SessionResource`: `SESSION_STEPS`, the `<step>_update_session` callbacks, `prepare_main_signature`, and
  `DGSessionInputRequired` for human-in-the-loop input.
- `PromptResource` and vendors: choosing a model by `Tag`, structured output via a Pydantic `output`, API keys.
- Testing with snapshots: `DATAGROWTH_STORAGE_SNAPSHOTS`, and why tests must not depend on the wall clock (see
  release A).

It describes the API of the bundle version it ships with, so each release's checklist below includes updating it.

---

## Release A: package 0.22.3, bundle 1.0.3 (green CI)

Nothing special: fix the tests, complete the requirements and add the bundle docs. After this, dependency updates can
start.

### A1. Fix the failing SessionResource tests

**Root cause.** None of the five failures is a code regression. They are time bombs in the stored data:

- `SessionResource._set_step_completed` sets the step expiry from the step Resource's storage retention:
  `expire_at=resource.purge_at if success else None` (`datagrowth/resources/session/pydantic.py:271`).
- `Resource.purge_at` defaults to *now + 30 days* (`datagrowth/resources/pydantic.py:52`).
- The snapshots under `tests/django_project/data/snapshots/adminpageresource/*/data.json` were recorded on
  2026-05-25. They contain `session_steps_completed.login.expire_at = 2026-06-24`.
- Once a test loads a stored `AdminSessionResource`, `is_ready()` checks `ResourceStepCompleted.is_valid()` against
  the wall clock. Since 2026-06-24 that returns False, and `success`/`content`/`next()` raise `DGSessionNotReady` via
  `_require_delegated_access` (`pydantic.py:156-160`).
- The failing tests are exactly the ones that load a stored resource. The failures began three days after the 0.22.2
  release.

I have not reproduced this locally because this checkout has no environment with the dependencies installed. The
dates in the snapshot data and in the CI traceback (`purge_at=2026-06-24`) match exactly, though.

**Why not re-record the snapshots or freeze time.** Re-recording breaks again after 30 days. Freezing time in the tests
hides a real bug: a stored, completed SessionResource becomes unreadable 30 days after extraction, even though its
content is cached and valid. Both are rejected.

**Fix,** in `datagrowth/resources/session/pydantic.py`:

1. **Step expiry follows the session, not storage.** Replace `resource.purge_at` in `_set_step_completed` with a hook,
   e.g. `get_step_expire_at(step, resource) -> datetime | None`. By default it returns `self.session.expire_at`, which
   the `<step>_update_session` callback has just set. `purge_at` means "storage may delete this", not "this login is no
   longer valid". With two expiry concepts, `is_ready()` and `extract()` (`Session.is_valid()`, `pydantic.py:135-139`)
   can disagree.
2. **Split "can make requests" from "has a result".**
   - Keep `is_ready()` as it is (steps completed *and currently valid*).
   - Change `is_completed()` to: steps completed *successfully* (expiry ignored) and `main.result is not None`.
   - `_require_delegated_access` raises `DGSessionNotReady` when steps never completed successfully, and
     `DGSessionNotCompleted` when `main.result` is missing. The existing tests for both errors keep passing.
   - `next()` on a resource whose session expired is fine, because the successor's `extract()` already resets the
     session and asks for inputs again.
3. **Keep the expired snapshots** as a regression fixture: data recorded with the old semantics stays readable.
4. **Add tests that don't depend on the calendar:**
   - A completed resource with expired steps can still be read.
   - The step `expire_at` equals `session.expire_at`.
   - The successor from `next()` raises `DGSessionInputRequired` when extracted without inputs.

**Done when:** `tox` is green, and still green with the clock set a year ahead (a manual `faketime` check, not a CI
dependency).

### A2. Complete the bundle requirements

`datagrowth/resources/http/pydantic.py:6` imports `bs4` at module level. The bundle `requirements.txt` is copied from
`requirements/dependencies.txt`, which contains neither `beautifulsoup4` nor `lxml`. They are only in
`requirements/django.txt`. A project that installs only the bundle requirements therefore gets an `ImportError` on
`HttpResource`.

- Move `beautifulsoup4` and `lxml` from `requirements/django.txt` to `requirements/dependencies.txt` at their current
  pins. `django.txt` already includes `dependencies.txt` through `-r`. Raising the pins (bs4 4.8.0 is from 2019) is
  part of the dependency updates, not of this release.

### A3. Housekeeping

- Add `v1/CHANGELOG.md` and `v1/AGENTS.md` (see above).
- Keep the uncommitted WIP out of the release commits (stash it or move it to a branch):
  `datagrowth/django/resources/{http,models,storage}.py`, the commented-out imports in
  `datagrowth/django/resources/__init__.py`, and the empty `tests/django_project/vendors/apache/test_pdf.py` and
  `models/apache/pdf.py`. These end up in the PyPI package even though the bundle doesn't include them.

### A4. Release

1. `datagrowth/version.py` → `0.22.3`; `bundle_version` → `1.0.3`; `invoke bundle.clean && invoke bundle.build`.
   The package version is bumped now so that `v1/CHANGELOG.md` and the User-Agent are already right, but nothing goes
   to PyPI.
2. Smoke test in a clean virtualenv with *only* `v1/requirements.txt` installed: import `HttpResource`,
   `SessionResource` and `OpenaiPromptResource`.
3. Create the tarball as described in `distribute.md` and attach it to a GitHub release with a bundle-only tag (e.g.
   `bundle-1.0.3`), so that `v0.22.3` stays free for the PyPI release in B. No `python -m build` / `twine upload`.

---

## Between A and B: dependency updates

Do these in their own PRs, starting from a green CI, so a failure always points at a single dependency bump. Start with
`beautifulsoup4`, then the development tooling, then Django patch versions. Record new minimums in
`requirements/dependencies.txt`, since that file defines what the bundle promises. This can run in parallel with B.

---

## Release B: bundle 1.0.4 (Anthropic vendor)

The vendor needs your supervision, so treat the list below as a review checklist to walk through together, one
commit per item, rather than as a single port.

**Versioning:** `datagrowth/version.py` stays at 0.22.3. Only `bundle_version` becomes 1.0.4. This release is when
0.22.3 goes to PyPI, with A's fixes and the Anthropic vendor in it:

- Root `CHANGELOG.md`: Anthropic gets a line in the **v0.22** section.
- `v1/CHANGELOG.md`: a `1.0.4 (datagrowth 0.22.3)` entry.
- Build and upload as described in `distribute.md`, attach the 1.0.4 tarball, and tag `v0.22.3`.

**Why it belongs in Datagrowth:** it only depends on Datagrowth and mirrors `datagrowth/vendors/openai`. Calling the
API with raw HTTP instead of the `anthropic` SDK is the right choice here: Datagrowth's value is signature hashing,
storage and replay over `HttpResource`, which the SDK would bypass. That's the same choice as for OpenAI.

The request shape already matches the current API: `anthropic-version: 2023-06-01`, adaptive thinking,
`output_config.effort`/`format`, the `server-side-fallback-2026-07-01` beta with `fallbacks: "default"`, the
`max_tokens`/`refusal` stop reasons, and skipping `fallback` blocks when collecting text. The 1M input / 128K output
limits are correct.

### Checklist

1. **Fix the broken import.** `anthropic_vendors/anthropic/__init__.py` imports `from vendors.anthropic.resources`,
   which resolves nowhere. Use `datagrowth.vendors.anthropic.resources`.
2. **Drop the `STORAGE = file_system` subclass from `__init__.py`.** Choosing a storage is an application decision,
   and `OpenaiPromptResource` ships with `STORAGE = None`.
3. **Move `ANTHROPIC_DEFAULTS` into `datagrowth.yml`** as an `anthropic:` section next to `openai:`, and delete the
   `register_defaults` block.
4. **Update the model list:**
   - Default to `claude-opus-5-5` ($4/$20 per MTok, cache reads $0.20) instead of `claude-opus-5`.
   - Add `claude-sonnet-5-5` ($2/$10, cache reads $0.10), `claude-fable-5-2` ($8/$40, cache reads $0.20) and
     `claude-haiku-5-5` ($0.10/$0.50 up to 100K prompt tokens; `LLMCosts` can't express the higher tier above that).
   - Double-check the `claude-fable-5-1` cache price (`0.25`). I couldn't verify it.
5. **Set a default `effort` in configuration** (e.g. `high`). Opus 5.5 defaults to `medium`, one level below Opus 5,
   so switching the default model alone makes outputs shallower without anyone noticing.
6. **Send `fallbacks` per model, not globally.** Haiku 5.5 has no server-side refusal fallback, and I couldn't confirm
   that Sonnet 5 accepts it. Add a flag on the model definition, and only send the beta header and parameter when it
   is set.
7. **Move the timeout override into `PromptResource`.** `model_post_init` re-fetches the extractor with the vendor's
   own `timeout`, because the requests extractor reads `http_resource.timeout` (30s). OpenAI has the same problem.
8. **Document, don't fix:** `get_token_usage()["total"]` leaves out cache tokens, and after a fallback the costs are
   priced as the requested model.
9. **Tests** that mirror `tests/vendors/openai/test_prompt_resource.py`: success, the `max_tokens` and `refusal` error
   codes, structured output, skipping thinking/fallback blocks, `served_by`, and the missing API key error.
10. **Bundle:** add `"vendors/anthropic/*"` to the manifest. Mention the vendor in `v1/AGENTS.md`. Delete
    `anthropic_vendors/`.

---

## Release C: package 0.23.0, bundle 1.1.0 (`get_body` and `media_type`)

This is the breaking release. The source is the patch in `automate_datagrowth/`. Its changelog lives in
`automate_datagrowth/version.py`. That directory is a patched copy of the *generated* bundle, so every change has to be
re-applied to `datagrowth/` according to the manifest renames, then `v1/` gets rebuilt:

| Bundle file (proposal) | Source file to change |
|---|---|
| `resources/base.py` | `datagrowth/resources/pydantic.py` |
| `resources/http/base.py` | `datagrowth/resources/http/pydantic.py` |
| `resources/session/base.py` | `datagrowth/resources/session/pydantic.py` |
| `resources/http/extractors/requests.py` | `datagrowth/resources/http/extractors/requests.py` |
| `utils/data.py`, `utils/encoding.py` (new) | `datagrowth/utils/data.py`, `datagrowth/utils/encoding.py` |
| `tests/*.py` | the library suite under `tests/` |

### C1. Binary-safe Results (the breaking part)

- **`Result.from_bytes`, `Result.body_encoding` (`"text"` or `"base64"`) and `Result.get_body()`.** This replaces the
  UTF-8 decoding with `"replace"`, which destroys PDFs and other binaries beyond recovery. Results stored before this
  version load with `body_encoding="text"`.
- **Why it breaks:** for binary Results, `Result.body` now contains base64, and `HttpResource.content` returns `bytes`.
  Every reader of `.body` has to switch to `get_body()`.
- **Text decoding** (`utils/encoding.py`): BOM, then the Content-Type charset, then the in-document declaration, then
  strict UTF-8, then windows-1252. This follows the WHATWG precedence and adds a strict UTF-8 attempt before the legacy
  fallback, which is the right choice for API traffic. Keep the docstring that explains why detection libraries and
  `Response.encoding` are not used.
- **Use the same decoding in all extractors.** The Django test-client extractor
  (`datagrowth/django/resources/extractors.py:27-50`) has the same `decode("utf-8", "replace")` code as the old
  `RequestsExtractor`. Switch it to `Result.from_bytes` too, or tests and production decode differently.
- **Snapshots:** write `main.pdf` and `main.bin` for binary content. For `unknown/unknown`, choose the extension based
  on the type of the data (`bytes` gives `bin`), because `from_bytes` stores non-UTF-8 unknown bodies as base64.
- **`FileSystemStorage.read`:** add a non-breaking `as_bytes=True` option so binary snapshots can be read back
  reliably. Leave the default return type alone.
- **Port `SessionResource.extract_main` keeping the returned main** (`self.main = main`). It's a real bug for main
  Resources that have their own storage, and it's part of the same patch. It could also be pulled into a 0.22.x
  release on its own if it starts to bite.

### C2. `content_type` → `media_type`

In this library `content_type` has almost always meant the *media type*: lowercased and without parameters. The
release names it that way internally. User code with `ct, data = rsc.content` keeps working, because tuple unpacking
doesn't depend on names. Renaming `ct` to `mt` is up to each repository.

**What gets renamed:** locals, parameters and helpers that hold or return a media type. Examples:
`HttpResource.content`, `_snapshot_extension`, `_serialize_snapshot_content`, the vendor `content` overrides and the
session snapshot code.

**What keeps the name `content_type`,** because there it really is the full header value, or renaming would break
stored data:

- `Result.content_type`: the raw Content-Type header including parameters, and a serialized field. Add the
  `Result.media_type` and `Result.charset` properties next to it.
- `Result.from_bytes(content_type, ...)`: it takes the header value.
- `DataPart.content_type` in `signatures.py`: a header value that is part of the signature hash.
- The legacy Django models (`generic.py`, `files.py`): out of scope, since they have database fields and migrations.

**Semantic alignment:** the first item of `content` becomes the media type for *every* Resource. Today
`HttpResource.content` already strips parameters, but the base `Resource.content` returns `result.content_type` as is,
charset included. Nobody relies on charsets in that value, so 0.23 removes the difference. Code that needs the charset
uses `result.charset`.

**Helpers** in `utils/data.py`:

- New: `get_media_type`, `is_json_media_type`, `is_xml_media_type`, `is_text_media_type`. The proposal's
  `is_xml_mimetype` and `is_text_mimetype` are new names that haven't been released, so they ship with the
  `media_type` names instead.
- Keep `is_json_mimetype` as a deprecated alias, because `processors/input/extraction.py`, the legacy `generic.py` and
  user code import it. Keep `JSON_MIMETYPE_PATTERN` too, marked deprecated.

### C3. NDJSON stays supported

The proposal drops NDJSON from JSON detection, so `application/x-ndjson` would become plain text. That's a regression,
so don't take that part of the patch. Instead:

- **Detection:** `is_json_media_type` (and the `is_json_mimetype` alias) keep matching NDJSON, as the old
  `application/(.*)json` pattern did. Legacy callers see no change. Add `is_ndjson_media_type` for
  `application/x-ndjson`, `application/ndjson` and `application/jsonl`.
- **Parsing:** today `HttpResource.content` runs `json.loads` on NDJSON bodies, which only works for single-line
  bodies and raises on anything longer. In 0.23 it checks NDJSON *before* JSON and returns a list of the parsed
  non-empty lines.
  - This changes behavior for single-record bodies: a list with one item instead of a dict. Put that in the v0.23
    changelog.
- **Snapshots:** NDJSON snapshots get an `ndjson` extension and are written line by line, not run through
  `json.dumps(json.loads(...))`.
- **Tests:** single-line and multi-line NDJSON, a trailing newline, and the media type variants.

### C4. Other proposal items

- Take as proposed: the broader JSON detection for `text/json`, `x-json`, any `+json` suffix and case-insensitive
  matching, and the bool return values.
- Don't ship tests inside the bundle. The bundle is unzipped into user projects, where pytest would collect them. Port
  `automate_datagrowth/tests/test_result_decoding.py` and `test_session_resource.py` into the library suite. They
  already import through the `*.pydantic` modules.
- Don't upstream `VERSION = "1.0.2+automate.1"` (it leaks into the User-Agent) or the changelog block in `version.py`.
  Its content goes into `CHANGELOG.md` and the commit messages.

### C5. Release

1. `datagrowth/version.py` → `0.23.0`; `bundle_version` → `1.1.0`; add `utils/encoding.py` to the manifest; rebuild,
   then diff `v1/` against `automate_datagrowth/`. The only expected differences are the deviations listed above.
2. `CHANGELOG.md` gets a new **v0.23** section:
   - `get_body()`, and that `.body` holds base64 for binaries.
   - `content` returns the media type everywhere.
   - The `media_type` helpers, with `is_json_mimetype` deprecated.
   - NDJSON parsing into lists.
   - The `extract_main` fix.
3. Add `1.1.0 (datagrowth 0.23.0)` to `v1/CHANGELOG.md`. Update `v1/AGENTS.md` (`mt, data = rsc.content` and
   `get_body()`).
4. `tox` green, the clean-virtualenv bundle smoke test, upload, tarball, and tag `v0.23.0`.

---

## Open questions

- Where do binary snapshots belong long term? Base64 inside `data.json` costs about 33% in size. A sidecar file is
  cleaner, but changes the storage layout. Something to consider after 1.1.0.
