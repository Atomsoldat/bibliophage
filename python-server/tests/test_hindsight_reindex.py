"""Unit tests for the Hindsight reindex entry point (src/hindsight/reindex.py).

Reindex replays every python-server document into the sidecar — the recovery
path after a mirror failure or a wiped bank (D6). It must work against an
empty Hindsight bank (no pre-existing Hindsight data required) and page
through all documents, retaining each under its python-server document_id.
"""

from __future__ import annotations

import pytest

from bibliophage_server.config import HindsightConfig
from bibliophage_server.hindsight.reindex import reindex


class FakeWrapper:
    def __init__(self) -> None:
        self.ensure_bank_calls = 0
        self.retained: list[tuple[str, str, str | None]] = []

    async def ensure_bank(self) -> None:
        self.ensure_bank_calls += 1

    async def retain(self, document_id: str, content: str, *, strategy=None) -> None:
        self.retained.append((document_id, content, strategy))


class FakePagedDb:
    """Returns documents across two pages to exercise pagination."""

    def __init__(self, docs) -> None:
        self._docs = docs

    async def search_documents(
        self,
        name_query=None,
        content_query=None,
        tag_filters=None,
        page_size=50,
        page_number=0,
    ):
        start = page_number * page_size
        page = self._docs[start : start + page_size]
        return page, len(self._docs)


@pytest.mark.unit
async def test_reindex_retains_every_document_once() -> None:
    # Each row carries DB-shaped tags ([{"name","values":[str,...]}]); reindex
    # resolves document_type -> strategy per row (default map: rules->canon,
    # campaign_notes->notes, absent->default canon).
    docs = [
        {
            "document_id": "doc-1",
            "content": "body one",
            "tags": [{"name": "document_type", "values": ["rules"]}],
        },
        {
            "document_id": "doc-2",
            "content": "body two",
            "tags": [{"name": "document_type", "values": ["campaign_notes"]}],
        },
        {"document_id": "doc-3", "content": "body three", "tags": []},
    ]
    wrapper = FakeWrapper()
    count = await reindex(wrapper, FakePagedDb(docs), HindsightConfig(), page_size=2)
    assert count == 3
    assert wrapper.retained == [
        ("doc-1", "body one", "canon"),
        ("doc-2", "body two", "notes"),
        ("doc-3", "body three", "canon"),
    ]


@pytest.mark.unit
async def test_reindex_ensures_bank_first() -> None:
    wrapper = FakeWrapper()
    await reindex(wrapper, FakePagedDb([]), HindsightConfig(), page_size=10)
    # Even against an empty store, the bank is ensured so recall won't 404.
    assert wrapper.ensure_bank_calls == 1


@pytest.mark.unit
async def test_reindex_against_empty_store_does_nothing() -> None:
    wrapper = FakeWrapper()
    count = await reindex(wrapper, FakePagedDb([]), HindsightConfig(), page_size=10)
    assert count == 0
    assert wrapper.retained == []
