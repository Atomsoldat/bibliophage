# Capability: hindsight-recall-tuning

## Purpose

Control what the chat path retrieves from Hindsight: expose Hindsight's own recall parameters through configuration, add a bibliophage-side cap on how many hits are kept, ship sensible documented defaults that make recall abstain on low-confidence queries and bound its size, and report how many hits were dropped and why — so retrieval is bounded, relevant, and accountable rather than wide-open.

## ADDED Requirements

### Requirement: Hindsight recall parameters are configurable pass-throughs

The recall query SHALL forward Hindsight recall parameters taken from a `[hindsight.recall]` configuration block whose keys mirror Hindsight's recall parameters (token budget, budget level, chunk token cap, fact types, per-stage score floors, rerank prune/dedup, prefer-observations). Only parameters that are set SHALL be forwarded; any parameter left unset SHALL be omitted so Hindsight applies its own default. With the block absent entirely, the recall query SHALL be equivalent to the prior behavior.

#### Scenario: Set parameters are forwarded, unset are omitted

- **WHEN** the chat path issues a recall and `[hindsight.recall]` sets some parameters and leaves others unset
- **THEN** the recall call carries exactly the set parameters and omits the unset ones, so Hindsight's own defaults apply to the unset ones

#### Scenario: Absent block preserves prior behavior

- **WHEN** no `[hindsight.recall]` configuration is present
- **THEN** the recall query forwards no extra parameters and behaves as it did before this capability

### Requirement: A bibliophage-side cap limits kept hits

The recall path SHALL apply a configurable `max_hits` cap from `[hindsight.recall.local]` that limits how many hits are kept after recall returns and hits are mapped. This cap SHALL be the only bibliophage-side narrowing — score-based filtering SHALL NOT be reimplemented locally, since Hindsight's score floors own that. When `max_hits` is unset, no local cap SHALL be applied.

#### Scenario: Kept hits are capped

- **WHEN** recall returns more mapped hits than the configured `max_hits`
- **THEN** only the first `max_hits` (highest-ranked) hits are kept and the remainder are dropped as an over-cap drop

#### Scenario: No local score filtering

- **WHEN** the local recall guard is configured
- **THEN** it caps hit count only and performs no score-based dropping of its own, leaving score floors to Hindsight's parameters

### Requirement: Sensible, documented recall defaults ship by default

The configuration SHALL ship with non-empty recall defaults that make recall abstain on low-confidence queries (a score floor) and bound recall size (a kept-hit cap), rather than leaving recall wide-open. Every shipped default SHALL be written explicitly in the configuration file with a comment stating what it does and how to adjust or disable it. The defaults SHALL be overridable and fully reversible by editing or blanking the configuration.

#### Scenario: An off-topic query abstains rather than returning weak matches

- **WHEN** a query has no good matches in the corpus and the default score floor is in effect
- **THEN** recall returns few or no hits instead of surfacing low-score unrelated content

#### Scenario: Defaults are explicit and reversible

- **WHEN** a user inspects the configuration file
- **THEN** each shipped recall default is present with an explanatory comment, and blanking or changing it restores wide-open or alternative behavior

### Requirement: The recall path reports dropped hits grouped by reason

The recall path SHALL return, alongside the kept hits, a count of hits dropped grouped by reason, using a fixed reason set (below score floor, over the kept-hit cap, reranker-pruned, missing/orphaned document). For drops the recall path performs itself (the cap, orphaned documents) the counts SHALL be exact; for drops Hindsight performs server-side before returning, the path SHALL report only what the recall response exposes and SHALL NOT fabricate counts.

#### Scenario: Local drops are counted exactly by reason

- **WHEN** recall keeps some hits and drops others to the `max_hits` cap or because their document no longer exists
- **THEN** the returned drop accounting reports the exact count for each such reason

#### Scenario: Server-side drops are not fabricated

- **WHEN** Hindsight applies a score floor or prune server-side before returning results
- **THEN** the recall path reports such drops only to the extent the response exposes them, and never invents a count it cannot observe
