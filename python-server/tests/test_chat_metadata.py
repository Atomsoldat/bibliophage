"""Unit tests for chat metadata population (surface-recall-transparency).

`_build_metadata_chunk` copies the recall adapter's per-hit inspection detail
and the drop summary into the `ChunkMetadata` proto. The pgvector fallback path
supplies neither, so those hits render with only the existing fields and the
drop summary is absent.
"""

from __future__ import annotations

import pytest

from bibliophage_server.chat.service import (
    ChatServiceImplementation,
    RetrievedChunkInfo,
)
from bibliophage_server.hindsight.recall import RecallScores


class _FakeLLM:
    model = "test-model"


def _svc() -> ChatServiceImplementation:
    svc = ChatServiceImplementation.__new__(ChatServiceImplementation)
    svc.llm = _FakeLLM()
    return svc


@pytest.mark.unit
def test_metadata_carries_per_hit_detail_and_drop_summary() -> None:
    svc = _svc()
    chunk = RetrievedChunkInfo(
        chunk_id="c1",
        document_id="doc-1",
        document_name="Player's Handbook",
        content="rules text",
        similarity=0.0,
        scores=RecallScores(final=0.8, reranker=0.8, semantic=0.6),
        tags=[
            {"name": "document_type", "values": ["rules"]},
            {"name": "genre", "values": ["fantasy"]},
        ],
        document_type="rules",
        is_memory=False,
        why_matched="matched on meaning",
    )
    out = svc._build_metadata_chunk(
        [],
        [chunk],
        {"over_max_hits": 3, "missing_document": 1},
    )
    md = out.metadata

    # Drop summary: one entry per reason, with counts.
    drops = {d.reason: d.count for d in md.dropped_hits}
    assert drops == {"over_max_hits": 3, "missing_document": 1}

    # Per-hit detail copied onto the proto RetrievedChunk.
    rc = md.retrieved_chunks[0]
    assert rc.document_name == "Player's Handbook"
    assert rc.HasField("score_final") and abs(rc.score_final - 0.8) < 1e-6
    assert rc.HasField("score_semantic")
    assert not rc.HasField("score_keyword")  # absent arm stays unset
    assert rc.why_matched == "matched on meaning"
    assert rc.document_type == "rules"
    assert rc.is_memory is False
    tags = {t.name: list(t.values) for t in rc.document_tags}
    assert tags == {"document_type": ["rules"], "genre": ["fantasy"]}


@pytest.mark.unit
def test_memory_hit_sets_is_memory_and_omits_document_metadata() -> None:
    svc = _svc()
    chunk = RetrievedChunkInfo(
        chunk_id="m1",
        document_id="",
        document_name="Conversation memory",
        content="a remembered fact",
        similarity=0.0,
        scores=RecallScores(final=0.5),
        tags=[],
        document_type=None,
        is_memory=True,
        why_matched=None,
    )
    out = svc._build_metadata_chunk([], [chunk], {})
    rc = out.metadata.retrieved_chunks[0]
    assert rc.is_memory is True
    assert not rc.HasField("document_type")
    assert list(rc.document_tags) == []
    assert rc.HasField("score_final")


@pytest.mark.unit
def test_fallback_minimal_view_has_no_drops_and_no_detail() -> None:
    # A pgvector-fallback chunk carries only the legacy fields; no drop summary,
    # no optional detail fields set.
    svc = _svc()
    chunk = RetrievedChunkInfo(
        chunk_id="c1",
        document_id="doc-1",
        document_name="Doc",
        content="text",
        similarity=0.73,
    )
    out = svc._build_metadata_chunk([], [chunk], {})
    md = out.metadata
    assert list(md.dropped_hits) == []
    rc = md.retrieved_chunks[0]
    assert abs(rc.similarity - 0.73) < 1e-6
    assert not rc.HasField("score_final")
    assert not rc.HasField("why_matched")
    assert not rc.HasField("is_memory")
    assert list(rc.document_tags) == []


# ---- recall hits reach the LLM prompt with honest relevance (bugfix) ------


@pytest.mark.unit
def test_memory_hit_prompt_uses_final_score_not_zero_similarity() -> None:
    # Regression: Hindsight hits have similarity=0.0, so the excerpt label used
    # to read "(0% relevant)" and the model disregarded recalled memory. The
    # prompt must use the real final score and frame memory as remembered.
    svc = _svc()
    chunk = RetrievedChunkInfo(
        chunk_id="m1",
        document_id="",
        document_name="Conversation memory",
        content="The user prefers to be addressed as Zarbustibal.",
        similarity=0.0,  # hardcoded for recall hits
        scores=RecallScores(final=0.91, reranker=0.82, semantic=0.69),
        is_memory=True,
        why_matched="matched on meaning",
    )
    messages = svc._build_llm_messages(
        user_message="Do you know my name?",
        context_documents=[],
        retrieved_chunks=[chunk],
        conversation_history=[],
        system_prompt=None,
    )
    system = messages[0].content
    assert "The user prefers to be addressed as Zarbustibal." in system
    # Memory framed as remembered context, not a document "From:", with no
    # relevance percentage (recall and pgvector scores aren't comparable).
    assert "Remembered from earlier" in system
    assert "relevant" not in system


@pytest.mark.unit
def test_document_hit_prompt_labels_source_without_percentage() -> None:
    svc = _svc()
    chunk = RetrievedChunkInfo(
        chunk_id="c1",
        document_id="doc-1",
        document_name="Player's Handbook",
        content="Monks use ki.",
        similarity=0.0,
        scores=RecallScores(final=0.77),
        is_memory=False,
    )
    messages = svc._build_llm_messages(
        user_message="monks?",
        context_documents=[],
        retrieved_chunks=[chunk],
        conversation_history=[],
        system_prompt=None,
    )
    system = messages[0].content
    assert "From: Player's Handbook" in system
    assert "relevant" not in system


@pytest.mark.unit
def test_pgvector_hit_prompt_labels_source_without_percentage() -> None:
    svc = _svc()
    chunk = RetrievedChunkInfo(
        chunk_id="c1",
        document_id="doc-1",
        document_name="Doc",
        content="text",
        similarity=0.64,
    )
    messages = svc._build_llm_messages(
        user_message="q",
        context_documents=[],
        retrieved_chunks=[chunk],
        conversation_history=[],
        system_prompt=None,
    )
    assert "From: Doc" in messages[0].content
    assert "relevant" not in messages[0].content
