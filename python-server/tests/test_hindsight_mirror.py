"""Unit tests for the Hindsight mirror hook (src/hindsight/mirror.py).

The mirror propagates authoritative document writes/deletes to the sidecar.
These tests assert, with a fake db and a fake mirror, that:
- store/update/load_pdf call the mirror's retain with the stored document_id + content
- delete calls the mirror's delete with the document_id
- the mirror runs AFTER the authoritative DB operation (ordering)

Degrade-safe behaviour (swallow errors, gate on enabled) is covered by the
`-k degrade` tests at the bottom (task 4).
"""

from __future__ import annotations

import datetime as _dt

import pytest

import bibliophage.v1alpha3.document_pb2 as document_api
import bibliophage.v1alpha3.pdf_pb2 as pdf_api
from bibliophage_server.config import HindsightConfig
from bibliophage_server.documents.service import DocumentServiceImplementation
from bibliophage_server.hindsight.mirror import HindsightMirror
from bibliophage_server.ingestion.service import LoadingServiceImplementation

_NOW = _dt.datetime(2026, 1, 1, tzinfo=_dt.UTC)


class RecordingMirror:
    """Stands in for HindsightMirror; records call order against a shared log."""

    def __init__(self, log: list) -> None:
        self._log = log

    async def mirror_store(
        self,
        document_id: str,
        content: str,
        document_type: str | None = None,
    ) -> None:
        self._log.append(("mirror_store", document_id, content, document_type))

    async def mirror_delete(self, document_id: str) -> None:
        self._log.append(("mirror_delete", document_id))


class FakeDocsDb:
    def __init__(self, log: list) -> None:
        self._log = log

    async def store_document(self, *, name, content, tags, metadata):
        self._log.append(("db.store_document", content))
        return {
            "document_id": "doc-stored",
            "character_count": len(content),
            "created_at": _NOW,
        }

    async def update_document(self, *, document_id, name, content, metadata):
        self._log.append(("db.update_document", document_id, content))
        return {"document_id": document_id}

    async def get_document_by_id(self, document_id):
        return {
            "document_id": document_id,
            "title": "n",
            "content": "updated body",
            "created_at": _NOW,
            "updated_at": _NOW,
            "character_count": 12,
            "tags": [],
            "metadata": None,
        }

    async def delete_document(self, document_id):
        self._log.append(("db.delete_document", document_id))
        return True


class FakePdfDb:
    def __init__(self, log: list) -> None:
        self._log = log

    async def store_document(self, *, name, content, tags, metadata):
        self._log.append(("db.store_document", content))
        return {"document_id": "doc-pdf", "created_at": _NOW}


class FakeXberg:
    async def process_pdf(self, *, pdf_bytes, pdf_name):
        return {
            "content": "pdf markdown body",
            "successful_batches": 1,
            "processed_batches": 1,
            "total_pages": 1,
        }


def _docs_service(log) -> DocumentServiceImplementation:
    svc = DocumentServiceImplementation(
        db=FakeDocsDb(log),
        mirror=RecordingMirror(log),
    )
    return svc


# ---- task 3.1: mirror on write / delete, after commit --------------------


@pytest.mark.unit
async def test_store_mirrors_after_commit() -> None:
    log: list = []
    svc = _docs_service(log)
    doc = document_api.Document(name="d", content="the body")
    # Tag the document with its type so the service forwards it to the mirror.
    t = doc.tags.add()
    t.name = "document_type"
    t.values.add(value="rules")
    await svc.store_document(document_api.StoreDocumentRequest(document=doc), None)
    assert ("db.store_document", "the body") in log
    assert ("mirror_store", "doc-stored", "the body", "rules") in log
    # ordering: db write precedes mirror
    assert log.index(("db.store_document", "the body")) < log.index(
        ("mirror_store", "doc-stored", "the body", "rules"),
    )


@pytest.mark.unit
async def test_update_mirrors_after_commit() -> None:
    log: list = []
    svc = _docs_service(log)
    doc = document_api.Document(id="doc-9", name="d", content="new body")
    t = doc.tags.add()
    t.name = "document_type"
    t.values.add(value="campaign_notes")
    await svc.update_document(document_api.UpdateDocumentRequest(document=doc), None)
    assert ("mirror_store", "doc-9", "new body", "campaign_notes") in log
    assert log.index(("db.update_document", "doc-9", "new body")) < log.index(
        ("mirror_store", "doc-9", "new body", "campaign_notes"),
    )


@pytest.mark.unit
async def test_delete_mirrors_after_commit() -> None:
    log: list = []
    svc = _docs_service(log)
    await svc.delete_document(document_api.DeleteDocumentRequest(id="doc-x"), None)
    assert ("db.delete_document", "doc-x") in log
    assert ("mirror_delete", "doc-x") in log
    assert log.index(("db.delete_document", "doc-x")) < log.index(
        ("mirror_delete", "doc-x"),
    )


@pytest.mark.unit
async def test_load_pdf_mirrors_markdown() -> None:
    log: list = []
    svc = LoadingServiceImplementation(
        db=FakePdfDb(log),
        xberg_pipeline=FakeXberg(),
        mirror=RecordingMirror(log),
    )
    pdf = pdf_api.Pdf(name="f.pdf")
    await svc.load_pdf(pdf_api.LoadPdfRequest(pdf=pdf, file_data=b"%PDF-1.4"), None)
    # No document_type tag supplied -> None flows through (mirror defaults it).
    assert ("mirror_store", "doc-pdf", "pdf markdown body", None) in log


# ---- task 4: degrade-safe --------------------------------------------------


class BoomClient:
    """Wrapper-shaped client whose retain/delete raise, to prove the mirror
    swallows the failure and the authoritative op still succeeds."""

    async def ensure_bank(self) -> None:
        pass

    async def retain(self, document_id: str, content: str, *, strategy=None) -> None:
        raise RuntimeError("sidecar down")

    async def delete(self, document_id: str) -> None:
        raise RuntimeError("sidecar down")


class RecordingClient:
    """Wrapper-shaped client that records retain calls incl. the strategy."""

    def __init__(self) -> None:
        self.retained: list[tuple] = []

    async def ensure_bank(self) -> None:
        pass

    async def retain(self, document_id: str, content: str, *, strategy=None) -> None:
        self.retained.append((document_id, content, strategy))

    async def delete(self, document_id: str) -> None:
        pass


@pytest.mark.unit
async def test_mirror_resolves_document_type_to_strategy() -> None:
    # default config: rules -> canon, campaign_notes -> notes, unknown -> canon.
    client = RecordingClient()
    mirror = HindsightMirror(HindsightConfig(enabled=True), client=client)
    await mirror.mirror_store("doc-r", "rule text", document_type="rules")
    await mirror.mirror_store("doc-n", "a note", document_type="campaign_notes")
    await mirror.mirror_store("doc-u", "mystery", document_type="who_knows")
    await mirror.mirror_store("doc-none", "untagged", document_type=None)
    assert client.retained == [
        ("doc-r", "rule text", "canon"),
        ("doc-n", "a note", "notes"),
        ("doc-u", "mystery", "canon"),  # unknown -> default strategy
        ("doc-none", "untagged", "canon"),  # absent -> default strategy
    ]


@pytest.mark.unit
async def test_degrade_store_succeeds_when_mirror_raises(caplog) -> None:
    import logging

    log: list = []
    # Real mirror (enabled) over a client that explodes: the mirror must
    # swallow + warn, and store_document must still report success.
    mirror = HindsightMirror(HindsightConfig(enabled=True), client=BoomClient())
    svc = DocumentServiceImplementation(db=FakeDocsDb(log), mirror=mirror)
    doc = document_api.Document(name="d", content="the body")
    with caplog.at_level(logging.WARNING):
        resp = await svc.store_document(
            document_api.StoreDocumentRequest(document=doc),
            None,
        )
    assert resp.success is True
    assert any("hindsight" in r.message.lower() for r in caplog.records)


@pytest.mark.unit
async def test_degrade_disabled_mirror_makes_no_client_call() -> None:
    # A HindsightMirror built from a disabled config must be a no-op: with a
    # client that explodes if touched, a store still succeeds and nothing fires.
    class ExplodingClient:
        async def ensure_bank(self):
            raise AssertionError("should not be called when disabled")

        async def retain(self, document_id, content, *, strategy=None):
            raise AssertionError("should not be called when disabled")

        async def delete(self, document_id):
            raise AssertionError("should not be called when disabled")

    cfg = HindsightConfig(enabled=False)
    mirror = HindsightMirror(cfg, client=ExplodingClient())
    # No exception == no client call.
    await mirror.mirror_store("doc-1", "body", document_type="rules")
    await mirror.mirror_delete("doc-1")
