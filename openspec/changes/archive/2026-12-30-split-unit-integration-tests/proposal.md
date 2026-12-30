## Why

`python-server`'s test suite already labels every test with a pytest marker (`unit` or `integration`, declared in `pyproject.toml:96-100`), but the `just test` recipe ignores them: `test *args: pytest tests {{args}}` (`python-server/Justfile:15-16`) runs the whole tree. So a developer who just wants fast feedback is forced to stand up the python-server on `:8000` and the pgvector container, because integration tests (`test_graph_db.py`, `test_document.py`, `test_graph_service.py`, `test_embedding.py`, `test_document_tags_db.py`, `test_tags_schema.py`, and the live-client half of `test_reconcile_embedding.py`) run unconditionally alongside the unit tests.

Two latent hazards make a naive marker filter unsafe today, both found by reading the tree:

- `tests/test_pdf.py::test_load_pdf_integration` takes the `pdf_client` fixture (hits `http://localhost:8000`) but carries only `@pytest.mark.asyncio` — no bucket marker. A `-m "not integration"` filter would sweep it INTO the unit run, where it would try to reach localhost during `just test` — the exact leak the split is meant to kill.
- Nothing stops the next test from landing with no marker at all, silently re-opening the same hole.

## What Changes

- Split the `test` recipe in `python-server/Justfile` so `just test` runs unit tests only (`pytest tests -m "not integration"`), and add a separate `just test-integration` target that runs `pytest tests -m integration`. No test files move — the split is marker-based, matching the existing `pyproject.toml` marker declarations.
- Add the missing `@pytest.mark.integration` marker to `tests/test_pdf.py::test_load_pdf_integration` so it is correctly bucketed and cannot leak into the unit run.
- Add a guard that FAILS the test run if any test function carries neither `@pytest.mark.unit` nor `@pytest.mark.integration`, so an unmarked test can no longer silently rot the split. Implemented as a `pytest_collection_modifyitems` hook in `tests/conftest.py` (sees every collected item, no plugin dependency).
- Leave `tests/test_pdf.py::test_pdf_creation` as `@integration`. It shells out to `pandoc` and tests the `sample_pdf` fixture rather than product code; whether pandoc counts as an "external dependency" is a separate question from the server/DB split and is explicitly out of scope here.

## Capabilities

This is a test-tooling / build change with no system-level behaviour change, so no capability specs apply (`skip_specs: true`).

## Impact

- Modified: `python-server/Justfile` — `test` recipe gains `-m "not integration"`; new `test-integration` recipe added.
- Modified: `python-server/tests/test_pdf.py` — add `@pytest.mark.integration` to `test_load_pdf_integration` (one decorator line).
- Modified: `python-server/tests/conftest.py` — add a `pytest_collection_modifyitems` hook that errors on any test missing both bucket markers.
- No change to `src/`, no API change, no dependency change.
- Pre-existing out-of-scope breakage (NOT introduced here): `tests/test_batch_size_calculator.py` imports `bibliophage_server.ingestion.batch_size_calculator`, a module that no longer exists under `src/` (stale `.pyc` caches confirm it was deleted). This currently aborts collection of the whole unit run. The split cannot report `just test` green until this dead test is resolved; see tasks.md §4. It is surfaced as a decision, not silently fixed.
