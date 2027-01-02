## Context

`hindsight/client.py::recall` calls `arecall(bank_id, query, include_chunks=...)` and nothing else. The installed client's `arecall` (verified against `hindsight_client.py` in the python-server venv) accepts, in addition: `types`, `max_tokens` (default 4096), `budget` ("low"/"mid"/"high", default "mid"), `include_chunks` + `max_chunk_tokens` (default 8192), `tags`/`tags_match`/`tag_groups`, `prefer_observations`, `rerank` (`{prune, dedup}`), `min_scores` (`{semantic, keyword, reranker, final}`), `temporal_window`, `query_timestamp`. So the control surface already exists; the python-server just never uses it.

Score semantics (verified against the upstream source at `/datengruft/programming/upstreams/hindsightai/hindsight`, `response_models.py::RecallScores` and `min_scores.py`):
- `final` — the value results are ranked by (reranker + recency/temporal/proof boosts); the safe per-result floor.
- `reranker` — cross-encoder relevance, normalized 0-1; None for passthrough rerankers.
- `min_scores.semantic`/`keyword` are RETRIEVAL-ARM cutoffs (per-arm, do NOT guarantee a floor on the fused result — a result surfaced by another arm can carry null there). `min_scores.reranker`/`final` are POST-QUERY per-result predicates — the docstring says explicitly: "Use them, not the retrieval floors, to make recall abstain on low-confidence queries."
- `min_scores.reranker` is REJECTED (400) when the reranker is rank-based (`RANK_SCORE_PROVIDERS = {"typesafe","decision_model"}`). bibliophage's default reranker is the local ONNX pointwise cross-encoder (`hs-rerank-1`), NOT in that set — so `min_scores.reranker` IS usable here. Confirm the configured reranker before relying on it; prefer `final` if unsure, since `final` is always valid.

The user's decisions: expose Hindsight's options AND add our own narrowing (scope "b"); the local layer is `max_hits` ONLY (no redundant score floors — Hindsight's `min_scores` owns score-flooring); and ship sensible defaults openly documented rather than leaving everything unset.

This change PRODUCES the drop reasons/counts that `surface-recall-transparency` consumes, and the recall knobs whose PARAMETER control `agentic-chat-over-ag-ui` notes carries over to an AG-UI recall node.

## Goals / Non-Goals

**Goals:**
1. Expose Hindsight's recall parameters through config, names mirroring `arecall`, forwarded only when set.
2. Add one bibliophage-side guard — `max_hits`, a post-recall result-count cap — that Hindsight's parameters do not cleanly provide.
3. Ship sensible defaults that (a) make recall abstain on low-confidence queries (the ice-cream fix) and (b) bound recall size, all written explicitly and commented in `bibliophage.toml`.
4. Produce drop accounting (count per reason) from the recall adapter, for `surface-recall-transparency` to display.

**Non-Goals:**
1. Duplicating score-flooring in the local layer — that is Hindsight's `min_scores`; the local layer is `max_hits` only.
2. Changing the chat path, prompt assembly, or the AG-UI direction.
3. Displaying the drops in the UI — that is `surface-recall-transparency`.
4. Tag-scoping recall by default — `tags`/`tag_groups` are exposed as pass-through knobs but not defaulted, since the design is one bank where recall spans everything.

## Decisions

### D-passthrough-mirrors-arecall: `[hindsight.recall]` keys mirror `arecall` 1:1
The config field names match Hindsight's parameter names (`max_tokens`, `budget`, `max_chunk_tokens`, `types`, `min_scores`, `rerank`, `prefer_observations`), so it is self-evidently "Hindsight's options." The wrapper forwards only fields the user set; unset fields are omitted from the `arecall` call so Hindsight's own default applies. This keeps bibliophage from re-encoding Hindsight's defaults and drifting from them.
Alternative considered: a bibliophage-invented abstraction over the knobs. Rejected — the user explicitly asked to expose Hindsight's options directly rather than invent new config; 1:1 names are the honest surface.

### D-local-is-maxhits-only: The only bibliophage-side narrowing is `max_hits`
A post-recall cap on kept-hit count is the one narrowing Hindsight's params do not give directly (it fuses arms and returns by token budget, not a simple top-N after fusion). Score-flooring is NOT reimplemented locally — `min_scores` does it server-side, and doing it twice would drift. `max_hits` lives under a clearly-separate `[hindsight.recall.local]` table so it reads as "ours, not Hindsight's."
Alternative considered: also a local `min_final_score`. Rejected per the user — redundant with `min_scores.final`.

### D-ship-defaults: Conservative, documented defaults rather than all-unset
The user wants sensible defaults, accepting them as long as they are stated plainly. The shipped defaults:
- a `min_scores` floor (the abstain lever — `reranker` when the default ONNX reranker is in use, or `final` as the always-valid fallback) set to a conservative starting value that makes off-topic queries return little/nothing;
- optionally `rerank.prune = true` (decision model drops judged-unhelpful results) if it is available without extra model cost;
- a bounded `max_hits`.
Every default is written explicitly in `bibliophage.toml` with a comment saying what it does and that the score floor is tunable. The exact floor NUMBER is not inventible from source (the `final` score is unbounded; `reranker` is 0-1 but its useful cutoff is corpus-dependent) — it is chosen empirically at implementation against the real corpus, documented as a starting point, and the config comment tells the user how to adjust or disable it.
Alternative considered: leave everything unset (no behavior change until tuned). Rejected per the user's explicit preference for sensible defaults, given they are openly documented.

### D-drops-by-reason: The adapter returns drop counts grouped by reason
The recall adapter already drops orphaned-document hits; this change adds `max_hits` drops (and surfaces that Hindsight's `min_scores` dropped hits, insofar as that is observable). The adapter returns, with the kept hits, a count per reason. The reason set is fixed here so `surface-recall-transparency` can rely on it: `below_score_floor`, `over_max_hits`, `reranker_pruned`, `missing_document`. Reasons the adapter cannot directly observe (server-side `min_scores`/prune drops, which Hindsight applies before returning) are reported only to the extent the recall response exposes them; the adapter never fabricates a count.
Alternative considered: return only kept hits and let the UI infer drops. Rejected — only the adapter knows the cause, and for server-side drops only what the response reveals is truthful.

## Risks / Trade-offs

- The default `min_scores` floor value is empirical, not derivable from source. → Choose it against the real corpus at implementation, document it as a starting point with adjust/disable instructions; wrong-but-documented beats hidden. A too-high floor makes recall over-abstain (visible: fewer hits), a too-low one under-filters (the status quo) — both safe and tunable.
- Server-side drops (`min_scores`, `rerank.prune`) happen inside Hindsight before the response, so the adapter may not see exact per-reason counts for them. → Report only what the response exposes; never fabricate. `surface-recall-transparency` displays what is truthfully available.
- `min_scores.reranker` 400s on a rank-based reranker. → Default to `reranker` only when the configured reranker is the pointwise ONNX default; otherwise default the floor to `final` (always valid). Make the choice explicit in config so a reranker change is a config change, not a silent 400.
- Shipping a non-None default changes behavior vs. today. → Intended and wanted by the user; made safe by being explicit/commented and trivially reversible (blank the value).

## Open Questions

- The starting numeric value for the default score floor — chosen empirically at implementation against the DnD corpus, documented, tunable. Not invented here.
- Whether `rerank.prune = true` is free enough to default on (it may cost an extra decision-model request per recall) — confirm the cost against the installed engine before defaulting it; if it adds latency/cost, leave it off-by-default and rely on the `min_scores` floor.
- A sensible default `max_hits` number — pick a conservative bound (e.g. small double digits) that keeps the prompt bounded without starving context; documented and tunable.
