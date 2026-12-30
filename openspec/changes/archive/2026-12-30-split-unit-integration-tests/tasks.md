## 1. Fix the mislabelled integration test

- [x] 1.1 In `python-server/tests/test_pdf.py`, add `@pytest.mark.integration` to `test_load_pdf_integration` (it currently has only `@pytest.mark.asyncio` yet takes the `pdf_client` fixture that reaches `:8000`). Leave `test_pdf_creation` as `@integration`.
- [x] 1.2 Verify: `cd python-server && uv run --extra dev pytest tests/test_pdf.py --collect-only -q -m integration` lists BOTH `test_pdf_creation` and `test_load_pdf_integration`; the same collect with `-m "not integration"` lists neither. CONFIRMED: `-m "not integration"` collects 0 from this file, both are integration.

## 2. Missing-marker guard (red first)

- [x] 2.1 RED: add a test that proves the guard rejects an unmarked test. Committed `tests/test_marker_guard.py` drives a nested `pytester` session with a copy of the guard and one undecorated test, asserting the run errors and names the offender. Confirmed genuinely RED: with no guard, the unmarked test passes (ret 0), so the rejection assertion depends on the guard.
- [x] 2.2 GREEN: implement `pytest_collection_modifyitems(config, items)` in `python-server/tests/conftest.py`. For each `pytest.Function` with no `unit`/`integration` marker (`get_closest_marker`), collect its nodeid; if any, raise `pytest.UsageError` listing every offender and the fix. `test_marker_guard.py` now passes (2 passed).
- [x] 2.3 Verify the guard does NOT false-positive on the real suite: `uv run --extra dev pytest tests --collect-only -q` — 121 tests collected, guard raised no marker complaint (the only collection error at the time was the pre-existing `batch_size_calculator` import from §4, since removed).

## 3. Split the Justfile recipes

- [x] 3.1 In `python-server/Justfile`, change the `test` recipe body to `uv run --extra dev pytest tests -m "not integration" {{args}}`.
- [x] 3.2 Add a `test-integration *args:` recipe with body `uv run --extra dev pytest tests -m integration {{args}}`, with a comment noting it needs the python-server on `:8000` and the pgvector container up.
- [x] 3.3 Verify: `just test --collect-only -q` collects only non-integration tests (42 integration deselected); `just test-integration --collect-only -q` collects only the 42 integration tests. CONFIRMED complementary: 79 unit + 42 integration = 121. (Count is 42, not the 41 estimated when this task was drafted.)

## 4. Pre-existing dead tests (decision, not silent fix)

- [x] 4.1 NOTE: `tests/test_batch_size_calculator.py` imported `bibliophage_server.ingestion.batch_size_calculator`, removed under `src/` in commit `35afae8 "remove docling code"` (only stale `.pyc` caches remained; `calculate_batch_size` exists nowhere in `src/`). Aborted collection of the whole unit run, unrelated to the split. RESOLUTION: user dropped the orphaned test file. A SECOND instance of the same `35afae8` rot then surfaced — `tests/test_ingestion_classification.py` monkeypatched `ingestion.service.DoclingPipeline` (now `XbergPipeline`), expected a sync `process_pdf(use_smart_batching=, memory_per_page_mb=)` (now `async process_pdf(pdf_bytes=, pdf_name=)`), and never supplied the `mirror` dependency the service gained — 5 setup errors. The behaviour it asserts (no `source_type`, no `publication_type`, caller tags pass through) is still live in `load_pdf`, so per user's choice it was REPAIRED, not dropped: switched to constructor injection (`_FakeXberg` + `_NoopMirror` + existing `_FakeDb`), matching the `test_hindsight_mirror.py` pattern; assertions unchanged.
- [x] 4.2 After the §4.1 resolutions: `cd python-server && just test` runs to completion — 79 passed, 42 deselected, 0 errors, no `:8000`/DB contact. Green, not green-above-baseline: the baseline breakage was resolved, not papered over.

## 5. Verification (maps to the three goals)

- [x] 5.1 Goal 1 — `just test` is unit-only and offline: with the stack DOWN, `just test` runs 79 unit tests to green with no connection attempt to `:8000` or Postgres.
- [x] 5.2 Goal 2 — `just test-integration` is integration-only: `just test-integration --collect-only -q` selects exactly the 42 integration-marked tests (79 deselected). Collection only — per user instruction the integration suite was NOT run live (needs server + pgvector container up).
- [x] 5.3 Goal 3 — guard is live: stripped the `@pytest.mark.unit` from `test_dict_to_proto_empty_dict_yields_default_metadata`, ran `just test` → failed (exit 4) naming that exact test; restored the marker → 79 passed again (sentinel-test pattern).
- [x] 5.4 Run `openspec validate split-unit-integration-tests --strict` — "Change 'split-unit-integration-tests' is valid".
