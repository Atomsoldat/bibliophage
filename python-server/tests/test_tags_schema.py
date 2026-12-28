"""Tests for the `tags.colour` column added to `documents.sql` (task 2.1).

These talk directly to Postgres (no python-server / RPC layer, no TagService
implementation — that's tasks 2.2-2.4, not yet implemented) and require the
dev-environment pgvector container to be running, per the existing
`integration` convention (see test_document_tags_db.py, test_graph_db.py).
"""

import logging

import psycopg
import pytest

from bibliophage_server.db.postgres_db import (
    BibliophageDatabase,
    close_database,
    get_postgres_db,
)

logger = logging.getLogger(__name__)


@pytest.fixture
async def tag_db():
    """Initialise the database singleton with schema, yield it, then close."""
    db = get_postgres_db()
    await db.ensure_initialised()
    await db.initialise_schema()
    yield db
    await close_database()


async def _delete_tag(db: BibliophageDatabase, title: str) -> None:
    await db.execute("DELETE FROM tags WHERE title = %(title)s", {"title": title})


@pytest.mark.integration
async def test_tag_colour_defaults_to_null(tag_db):
    await tag_db.execute(
        "INSERT INTO tags (title) VALUES (%(title)s) ON CONFLICT (title) DO NOTHING",
        {"title": "no-colour-tag"},
    )

    try:
        row = await tag_db.fetchone(
            "SELECT colour FROM tags WHERE title = %(title)s",
            {"title": "no-colour-tag"},
        )
        assert row["colour"] is None
    finally:
        await _delete_tag(tag_db, "no-colour-tag")


@pytest.mark.integration
async def test_tag_colour_accepts_valid_hex_code(tag_db):
    await tag_db.execute(
        "INSERT INTO tags (title, colour) VALUES (%(title)s, %(colour)s) "
        "ON CONFLICT (title) DO UPDATE SET colour = EXCLUDED.colour",
        {"title": "colourful-tag", "colour": "#a1b2c3"},
    )

    try:
        row = await tag_db.fetchone(
            "SELECT colour FROM tags WHERE title = %(title)s",
            {"title": "colourful-tag"},
        )
        assert row["colour"] == "#a1b2c3"
    finally:
        await _delete_tag(tag_db, "colourful-tag")


@pytest.mark.integration
async def test_tag_colour_rejects_malformed_hex_code(tag_db):
    with pytest.raises(psycopg.errors.CheckViolation):
        await tag_db.execute(
            "INSERT INTO tags (title, colour) VALUES (%(title)s, %(colour)s)",
            {"title": "bad-colour-tag", "colour": "not-a-colour"},
        )


@pytest.mark.integration
async def test_tag_colour_rejects_short_hex_code(tag_db):
    with pytest.raises(psycopg.errors.CheckViolation):
        await tag_db.execute(
            "INSERT INTO tags (title, colour) VALUES (%(title)s, %(colour)s)",
            {"title": "short-colour-tag", "colour": "#fff"},
        )
