## Context

`python-server/tests/` holds 21 test files, flat, no `unit/` vs `integration/` subdirectories. 20 of them already carry a per-function `@pytest.mark.unit` or `@pytest.mark.integration` decorator; the markers are declared in `pyproject.toml:96-100` with `--strict-markers` on. The classification is well understood (verified by reading every file):

- Integration = needs an external process: a `*_client` fixture from `conftest.py` (reaches `http://localhost:8000`), or a direct `get_postgres_db()` + `ensure_initialised()` connection to the pgvector container. Files: `test_document.py`, `test_document_tags_db.py`, `test_embedding.py`, `test_graph_db.py`, `test_graph_service.py`, `test_tags_schema.py`, plus the live-client scenarios in `test_reconcile_embedding.py` and `test_pdf.py`.
- Unit = everything faked / monkeypatched: pure functions, pydantic/TOML config in `tmp_path`, proto converters, services over fake dbs/clients. No network, no DB, no subprocess.
- A single file legitimately holds both markers (`test_reconcile_embedding.py` has live-client scenarios AND pure `_diff_boundaries` set-logic tests) — so the split is per-function, not per-file, and a directory move would be wrong.

Verified against the installed pytest (9.0.x, via `uv run pytest`): `pytest tests -m "not integration"` collects 78 tests and deselects 41; the marker gate works as intended.

## Goals / Non-Goals

Goals:
1. `just test` runs only unit tests — fast, no server, no database.
2. `just test-integration` runs only integration tests, for when the stack is up.
3. An unmarked test cannot silently leak into the wrong bucket — missing-marker is a hard failure.

Non-Goals:
1. Moving test files into `unit/` / `integration/` directories — the per-function split rules this out and markers already exist.
2. Re-litigating whether `pandoc`-shelling `test_pdf_creation` is "really" integration — left `@integration`, out of scope.
3. Fixing the pre-existing dead `test_batch_size_calculator.py` import as part of the split — flagged as a separate decision (tasks.md §4).

## Decisions

### Marker-based gate, not directory-based
Gate `just test` with `pytest -m "not integration"` and add `test-integration` with `-m integration`. Keeps files where they are; honours the existing marker investment; correctly handles the mixed file that carries both markers.
Alternative considered: physically move files into `tests/unit/` and `tests/integration/`. Rejected — `test_reconcile_embedding.py` holds both unit and integration functions, so no single directory is correct for it, and a move churns 20 already-correct files for no gain.

### The unmarked leaker gets the correct marker, not a filter workaround
`test_load_pdf_integration` hits `:8000` but has no bucket marker, so `-m "not integration"` would pull it into the unit run. Fix it at the source: add `@pytest.mark.integration`.
Alternative considered: broaden the unit filter to also exclude `asyncio`-only tests. Rejected — that is a filter papering over a mislabelled test; the test is genuinely integration and should say so.

### Missing-marker guard as a `pytest_collection_modifyitems` hook in conftest.py
A collection hook sees every collected item and can fail the run listing each test that has neither `unit` nor `integration` in `item.iter_markers()`. Lives in `tests/conftest.py`, needs no plugin, and fires on both `just test` and `just test-integration`.
Alternative considered: a standalone CI/lint script that greps for decorators. Rejected — grep can't see parametrize/class-level markers reliably and wouldn't run as part of the normal test invocation; the hook runs exactly when tests run.
Alternative considered: rely on `--strict-markers` alone. Rejected — `--strict-markers` only rejects *unknown* markers, it does not require that a known marker be *present*; an undecorated test passes it cleanly.

## Risks / Trade-offs

- The guard fires on EVERY test function including future ones, so a contributor who forgets a marker gets a failing run. → Acceptable: that is the whole point, and the failure message names the offending test and tells the contributor which marker to add.
- The guard must not trip on non-test collected items (e.g. doctest items, if ever enabled). → Mitigated by scoping the check to `pytest.Function` items under `tests/` and reading `iter_markers()`, which is empty-safe.
- `just test` cannot be proven green while `test_batch_size_calculator.py` fails to import. → Mitigated by making §4 an explicit decision task with a baseline note, per the repo's "applying into a red baseline" convention — the split's own files are verified independently green.
