"""Unit tests for the startup embedding-dimension assertion (server.lifespan).

Network- and DB-free: the embedding call, DB bootstrap, and shutdown are
stubbed so only the dimension check is exercised.
Covers:
- task 4.1: startup aborts loudly when the embedding dim != EMBEDDING_DIMENSION,
  and proceeds when they match.
- the EMBEDDING_DIMENSION constant stays in sync with the VECTOR(N) in
  vectors.sql (guard against the two hardcoded copies drifting apart).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import bibliophage_server.server as server_mod
from bibliophage_server.config import EMBEDDING_DIMENSION

_VECTORS_SQL = Path(server_mod.__file__).parent / "db" / "schema" / "vectors.sql"


@pytest.mark.unit
def test_embedding_dimension_matches_sql_schema() -> None:
    # EMBEDDING_DIMENSION and the `embedding VECTOR(N)` column are two hardcoded
    # copies of the same design constant; this guards them against drifting.
    sql = _VECTORS_SQL.read_text(encoding="utf-8")
    match = re.search(r"embedding\s+VECTOR\((\d+)\)", sql, re.IGNORECASE)
    assert match is not None
    assert int(match.group(1)) == EMBEDDING_DIMENSION


class _FakeDB:
    async def ensure_initialised(self) -> None: ...
    async def initialise_schema(self) -> None: ...


def _stub_db(monkeypatch) -> None:
    monkeypatch.setattr(server_mod.postgres_db, "get_postgres_db", lambda: _FakeDB())

    async def _noop_close() -> None: ...

    monkeypatch.setattr(server_mod.postgres_db, "close_database", _noop_close)


@pytest.mark.unit
async def test_lifespan_proceeds_when_dim_matches(monkeypatch) -> None:
    _stub_db(monkeypatch)
    monkeypatch.setattr(
        server_mod, "embed_query", lambda _t: [0.0] * EMBEDDING_DIMENSION
    )

    entered = False
    async with server_mod.lifespan(server_mod.api_server):
        entered = True
    assert entered


@pytest.mark.unit
async def test_lifespan_aborts_on_dim_mismatch(monkeypatch, capsys) -> None:
    _stub_db(monkeypatch)
    wrong_dim = EMBEDDING_DIMENSION - 256
    monkeypatch.setattr(server_mod, "embed_query", lambda _t: [0.0] * wrong_dim)

    with pytest.raises(SystemExit) as exc:
        async with server_mod.lifespan(server_mod.api_server):
            pass

    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert str(wrong_dim) in err
    assert str(EMBEDDING_DIMENSION) in err
    assert "Traceback" not in err
