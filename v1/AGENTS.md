## Agent instructions

This file describes how agents can use ``datagrowth`` for creating integrations and gather data from external sources.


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
- Snapshots are found by signature hash. Inputs must produce the same signature on every machine and every run, so
  don't put timestamps, random values or machine-specific absolute paths in them.
- Commit recorded snapshots together with the tests that use them. When re-recording changes a hash, delete the
  snapshot that's no longer used.
