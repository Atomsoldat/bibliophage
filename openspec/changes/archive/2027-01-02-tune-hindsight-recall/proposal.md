## Why

The python-server queries Hindsight recall with only `bank_id`, `query`, `include_chunks` (`hindsight/client.py::recall` → `arecall`). It passes none of `arecall`'s control parameters, so recall runs on Hindsight's own wide-open defaults: no relevance floor, no result cap, default token budgets. Two concrete consequences: (1) a chat turn's recalled context reached ~10k tokens (114 facts / 15 chunks in one observed recall), feeding the prompt-overflow that already broke chat; (2) an off-topic query (e.g. "ice cream" against a DnD rulebook corpus) returns the reranker's top-by-score results regardless of how weak those scores are, so license boilerplate and unrelated text surface — there is no score floor to make recall abstain.

The installed Hindsight client already exposes the knobs to fix this — `min_scores` (per-stage score floors), `rerank` (prune/dedup), `max_tokens`, `budget`, `max_chunk_tokens`, `types` — the python-server simply never uses them. This change exposes those knobs through configuration, ships sensible defaults that make recall abstain on low-confidence queries and bound its size, and adds one bibliophage-side guard (`max_hits`) that Hindsight's parameters do not cleanly provide.

## What Changes

- Expose Hindsight's recall parameters via a new `[hindsight.recall]` config block whose keys mirror `arecall` 1:1 (so it is obvious these are Hindsight's own options): `max_tokens`, `budget`, `max_chunk_tokens`, `types`, `min_scores` (`semantic`/`keyword`/`reranker`/`final`), `rerank` (`prune`/`dedup`), `prefer_observations`. The recall wrapper forwards only the set ones; anything unset is omitted so Hindsight applies its own default.
- Add a separate, clearly-labelled bibliophage-side guard `[hindsight.recall.local]` with a single knob: `max_hits` — a hard cap on how many hits the adapter keeps after recall returns. This is the one narrowing Hindsight's parameters do not give directly (a post-fusion result-count lid); score-flooring is NOT duplicated here (that is Hindsight's `min_scores`).
- Ship sensible, openly-documented defaults rather than leaving everything unset: a `min_scores` floor that makes recall abstain on low-confidence queries (addressing the ice-cream symptom) and/or `rerank.prune`, plus a bounded `max_hits`. Every default is written explicitly in `bibliophage.toml` with a comment explaining what it does and that the score floor is tunable, so nothing is hidden.
- The recall adapter applies the local `max_hits` cap after mapping hits, and counts how many hits it dropped and why (below floor — reported by Hindsight, beyond `max_hits` — our cap, reranker-pruned, orphaned document). These drop counts are returned alongside the kept hits. (They are consumed by the separate `surface-recall-transparency` change; this change only produces them.)
- Degrade-safe: with `[hindsight.recall]` absent the recall call is exactly as today. The defaults are conservative and documented; a user may blank them to restore wide-open recall.

## Capabilities

### New Capabilities
- `hindsight-recall-tuning`: the contract for controlling what recall retrieves — the `[hindsight.recall]` pass-through of Hindsight's recall parameters, the bibliophage-side `max_hits` guard, the shipped defaults (abstain-on-low-confidence + bounded size), and the drop accounting the adapter produces.

### Modified Capabilities
<!-- None as a spec delta: recall belongs to the archived hindsight-retrieval-sidecar capability, but that change is archived; this new capability owns the recall-control surface. The recall adapter code it touches is the same module, but the behavioral contract being ADDED (configurable knobs + defaults + drop accounting) is new, not a restatement of an existing requirement. -->

## Impact

- `python-server/src/bibliophage_server/config.py` — new `HindsightRecallConfig` (pass-through fields mirroring `arecall`) and `HindsightRecallLocalConfig` (`max_hits`), nested as `HindsightConfig.recall`. Sensible non-None defaults for the abstain floor / prune / `max_hits`.
- `python-server/src/bibliophage_server/hindsight/client.py` — `recall()` forwards the configured pass-through params to `arecall` (only those set), keeping the existing signature for callers.
- `python-server/src/bibliophage_server/hindsight/recall.py` — apply the local `max_hits` cap after mapping; count drops by reason and return them with the hits (a small result object or tuple, not just a list).
- `bibliophage.toml` — a commented `[hindsight.recall]` block documenting every knob and the shipped defaults, plus `[hindsight.recall.local].max_hits`, with a note that the `min_scores` floor is empirically tunable.
- New/extended tests under `python-server/tests/` — config parsing + defaults, client param forwarding (set vs. unset), adapter `max_hits` cap + drop counting (TDD red first).
