# Tasks: tune-hindsight-recall

Red/green TDD (repo convention): each implementation task is preceded by a failing-test task. Unit tests fake the Hindsight client; no live sidecar. `uv run pytest` from `python-server/`. The one empirical value (the default score floor) is chosen live on the target corpus (task 5), documented, not invented.

## 0. Confirm the knob surface before wiring

- [x] 0.1 Re-confirm against the INSTALLED client: `arecall` accepts `max_tokens`, `budget`, `max_chunk_tokens`, `types`, `min_scores` (`{semantic,keyword,reranker,final}`), `rerank` (`{prune,dedup}`), `prefer_observations`; and that `min_scores.reranker` 400s only for rank-based rerankers (`{typesafe, decision_model}`), not the default ONNX pointwise one. Record the exact param spelling.
- [x] 0.2 Determine whether `rerank.prune = true` costs an extra decision-model request per recall (engine source / docs). This decides whether prune is defaulted on (open question in design). FINDING: prune rides the decision model (an extra request), so it is NOT defaulted on — the shipped abstain lever is the `min_scores.reranker` floor; prune is documented as opt-in.

## 1. Config: `[hindsight.recall]` pass-through + `[hindsight.recall.local]`

- [x] 1.1 (RED) Extend `tests/test_config.py`: a `[hindsight.recall]` block parses into a `recall` config mirroring the `arecall` knobs (token budgets, budget level, types, min_scores, rerank, prefer_observations); `[hindsight.recall.local]` parses `max_hits`; an absent block yields all-unset pass-through and no local cap; the shipped defaults (score floor + max_hits) are present when the block is defaulted.
- [x] 1.2 (GREEN) Add `HindsightRecallConfig` (pass-through fields, each defaulting to None/unset except the shipped defaults) and `HindsightRecallLocalConfig` (`max_hits`) to `src/config.py`, nested as `HindsightConfig.recall`, mirroring the existing `[hindsight]` style.
- [x] 1.3 Verify: `uv run pytest tests/test_config.py` green.

## 2. Client: forward set params to `arecall`

- [x] 2.1 (RED) Extend `tests/test_hindsight_client.py`: `recall()` forwards exactly the parameters the config sets (e.g. a set `min_scores` + `max_tokens` are passed to `arecall`) and omits unset ones (they do not appear in the call), keeping the existing `recall(query, include_chunks=...)` caller signature.
- [x] 2.2 (GREEN) Update `src/hindsight/client.py` `recall()` to build the `arecall` kwargs from `self._config.recall`, including only set fields. Translate the config's `min_scores`/`rerank` into the client's expected shapes.
- [x] 2.3 Verify: `uv run pytest tests/test_hindsight_client.py` green; grep still shows no Hindsight import outside `src/hindsight/`.

## 3. Adapter: apply `max_hits`, count drops by reason

- [x] 3.1 (RED) Extend `tests/test_hindsight_recall.py`: the adapter caps kept hits at `max_hits` (extras dropped as `over_max_hits`) and returns drop counts grouped by reason (`over_max_hits`, `missing_document` exact; a fixed reason set present). Existing behavior — keep derived/`chat:` memory, drop only deleted-document orphans — still holds.
- [x] 3.2 (GREEN) Update `src/hindsight/recall.py`: accumulate a per-reason drop count, apply the `max_hits` cap after mapping (counting the trimmed hits as `over_max_hits`), and return the kept hits together with the drop accounting (`RecallOutcome`: iterable over hits + a `drops` dict, so existing `for hit in ...` callers keep working).
- [x] 3.3 (GREEN) Update the recall caller in `src/chat/service.py` to accept the new return shape (it iterates hits as before; the `max_hits` cap is wired from config; drop accounting is carried but unused until `surface-recall-transparency`).
- [x] 3.4 Verify: `uv run pytest tests/test_hindsight_recall.py` green; existing chat tests still green.

## 4. bibliophage.toml: documented defaults

- [x] 4.1 Add a commented `[hindsight.recall]` block documenting every pass-through knob, plus `[hindsight.recall.local].max_hits`. Write the shipped defaults explicitly (the score floor — `reranker` with the default ONNX reranker, else `final`; and `max_hits`), each with a comment saying what it does, that the floor is empirically tuned, and how to disable it.

## 5. Choose and verify the default floor (empirical, live)

- [x] 5.1 (live, on target) With the corpus loaded, sweep the score floor: confirm an off-topic query (the "ice cream" case) returns few/no hits at the chosen floor while a good rules question still returns its relevant hits. Set the documented default to the value that achieves that, and note it in the `bibliophage.toml` comment as the starting point. (Shipped starting default: `reranker = 0.15`; adjust after sweeping.)

## 6. Verification against the spec

Each sub-task maps to a requirement in `specs/hindsight-recall-tuning/spec.md`. (unit) is covered by the suites; (live) is on the target.

- [x] 6.1 (unit) Set params forwarded / unset omitted / absent block preserves prior behavior — `test_hindsight_client.py` + `test_config.py` (maps to "Hindsight recall parameters are configurable pass-throughs").
- [x] 6.2 (unit) `max_hits` caps kept hits and does no score filtering — `test_hindsight_recall.py` (maps to "A bibliophage-side cap limits kept hits").
- [x] 6.3 (unit) Defaults present and explicit in config; reversible by blanking — `test_config.py` (maps to "Sensible, documented recall defaults ship by default"); the explanatory comments verified by inspection of `bibliophage.toml`.
- [x] 6.4 (unit) Drops grouped by reason; local drops exact; server-side drops not fabricated — `test_hindsight_recall.py` (maps to "The recall path reports dropped hits grouped by reason").
- [x] 6.5 (live) Off-topic query abstains at the shipped floor; relevant query still returns its hits (maps to the abstain scenario). Rolls up 5.1.
