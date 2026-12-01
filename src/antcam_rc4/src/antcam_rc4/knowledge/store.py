"""SQLite knowledge store: sources, documents, chunks, cards and FTS5 search.

The store is intentionally local-first and dependency-free. Embeddings and a
graph layer can be added later without changing the document/card contracts.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from antcam_rc4.knowledge.models import Card, Chunk, SearchHit, Source

_RELIABILITY_RANK = {"A": 4, "B": 3, "C": 2, "D": 1}

_SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    authors TEXT NOT NULL DEFAULT '',
    year INTEGER,
    publisher TEXT NOT NULL DEFAULT '',
    doi TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    license TEXT NOT NULL DEFAULT '',
    access TEXT NOT NULL DEFAULT 'unknown',
    reliability TEXT NOT NULL DEFAULT 'B',
    language TEXT NOT NULL DEFAULT 'en',
    notes TEXT NOT NULL DEFAULT '',
    redistributable INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id),
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE,
    format TEXT NOT NULL,
    title TEXT NOT NULL,
    language TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    page INTEGER,
    text TEXT NOT NULL,
    token_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    source_id TEXT REFERENCES sources(id),
    reliability TEXT NOT NULL DEFAULT 'B',
    tags TEXT NOT NULL DEFAULT '[]',
    data TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text,
    heading,
    content='chunks',
    content_rowid='id'
);

CREATE VIRTUAL TABLE IF NOT EXISTS cards_fts USING fts5(
    title,
    body,
    tags,
    content='cards',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text, heading) VALUES (new.id, new.text, new.heading);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, heading) VALUES ('delete', old.id, old.text, old.heading);
END;
CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, heading) VALUES ('delete', old.id, old.text, old.heading);
    INSERT INTO chunks_fts(rowid, text, heading) VALUES (new.id, new.text, new.heading);
END;

CREATE TRIGGER IF NOT EXISTS cards_ai AFTER INSERT ON cards BEGIN
    INSERT INTO cards_fts(rowid, title, body, tags) VALUES (new.rowid, new.title, new.body, new.tags);
END;
CREATE TRIGGER IF NOT EXISTS cards_ad AFTER DELETE ON cards BEGIN
    INSERT INTO cards_fts(cards_fts, rowid, title, body, tags)
    VALUES ('delete', old.rowid, old.title, old.body, old.tags);
END;
CREATE TRIGGER IF NOT EXISTS cards_au AFTER UPDATE ON cards BEGIN
    INSERT INTO cards_fts(cards_fts, rowid, title, body, tags)
    VALUES ('delete', old.rowid, old.title, old.body, old.tags);
    INSERT INTO cards_fts(rowid, title, body, tags)
    VALUES (new.rowid, new.title, new.body, new.tags);
END;
"""


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _fts_query(query: str) -> str:
    """Turn a natural-language query into a safe FTS5 OR query."""
    tokens = re.findall(r"[\w]+", query, flags=re.UNICODE)
    if not tokens:
        return ""
    return " OR ".join(f'"{token}"' for token in tokens)


def _access_clause(column: str, access: str | None) -> tuple[str, list[object]]:
    if access is None:
        return "", []
    if access == "free":
        return f" AND {column} IN ('free','open')", []
    return f" AND {column} = ?", [access]


class KnowledgeStore:
    """A local SQLite knowledge base with FTS5 retrieval."""

    def __init__(self, path: str | Path, *, create: bool = True) -> None:
        self.path = Path(path)
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if create:
            self._conn.executescript(_SCHEMA)
            self._migrate()
            self._conn.commit()

    def _migrate(self) -> None:
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(sources)")}
        if "access" not in columns:
            self._conn.execute("ALTER TABLE sources ADD COLUMN access TEXT NOT NULL DEFAULT 'unknown'")

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> KnowledgeStore:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    # ------------------------------------------------------------------ sources
    def add_source(self, source: Source) -> None:
        self._conn.execute(
            """
            INSERT INTO sources (
                id, title, kind, authors, year, publisher, doi, url, license, access,
                reliability, language, notes, redistributable
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title, kind=excluded.kind, authors=excluded.authors,
                year=excluded.year, publisher=excluded.publisher, doi=excluded.doi,
                url=excluded.url, license=excluded.license, access=excluded.access,
                reliability=excluded.reliability, language=excluded.language,
                notes=excluded.notes, redistributable=excluded.redistributable
            """,
            (
                source.id,
                source.title,
                source.kind,
                source.authors,
                source.year,
                source.publisher,
                source.doi,
                source.url,
                source.license,
                source.access,
                source.reliability,
                source.language,
                source.notes,
                int(source.redistributable),
            ),
        )
        self._conn.commit()

    def import_sources(self, sources: list[Source]) -> int:
        for source in sources:
            self.add_source(source)
        return len(sources)

    def get_source(self, source_id: str) -> Source | None:
        row = self._conn.execute("SELECT * FROM sources WHERE id = ?", (source_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["redistributable"] = bool(data["redistributable"])
        return Source.from_dict(data)

    def list_sources(self, *, access: str | None = None) -> list[Source]:
        if access is None:
            rows = self._conn.execute("SELECT * FROM sources ORDER BY title").fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM sources WHERE access = ? ORDER BY title", (access,)).fetchall()
        result = []
        for row in rows:
            data = dict(row)
            data["redistributable"] = bool(data["redistributable"])
            result.append(Source.from_dict(data))
        return result

    # ------------------------------------------------------------------ documents
    def add_document(
        self,
        *,
        document_id: str,
        source_id: str,
        path: str,
        sha256: str,
        format: str,
        title: str,
        language: str,
    ) -> bool:
        """Insert a document; False when the same content hash already exists."""
        try:
            self._conn.execute(
                """
                INSERT INTO documents (id, source_id, path, sha256, format, title, language, ingested_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (document_id, source_id, path, sha256, format, title, language, _now()),
            )
            self._conn.commit()
            return True
        except sqlite3.IntegrityError:
            self._conn.rollback()
            return False

    def add_chunks(self, chunks: list[Chunk]) -> int:
        if not chunks:
            return 0
        self._conn.executemany(
            """
            INSERT INTO chunks (document_id, ordinal, heading, page, text, token_count)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            [(c.document_id, c.ordinal, c.heading, c.page, c.text, c.token_count) for c in chunks],
        )
        self._conn.commit()
        return len(chunks)

    # ------------------------------------------------------------------ cards
    def add_card(self, card: Card) -> None:
        created_at = card.created_at or _now()
        self._conn.execute(
            """
            INSERT INTO cards (id, kind, title, body, source_id, reliability, tags, data, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                kind=excluded.kind, title=excluded.title, body=excluded.body,
                source_id=excluded.source_id, reliability=excluded.reliability,
                tags=excluded.tags, data=excluded.data
            """,
            (
                card.id,
                card.kind,
                card.title,
                card.body,
                card.source_id,
                card.reliability,
                json.dumps(list(card.tags), ensure_ascii=False),
                json.dumps(card.data, ensure_ascii=False, sort_keys=True),
                created_at,
            ),
        )
        self._conn.commit()

    def import_cards(self, cards: list[Card]) -> int:
        for card in cards:
            self.add_card(card)
        return len(cards)

    # ------------------------------------------------------------------ search
    def search(
        self,
        query: str,
        *,
        limit: int = 10,
        source_kind: str | None = None,
        min_reliability: str | None = None,
        access: str | None = None,
    ) -> list[SearchHit]:
        """Hybrid-ready lexical search over chunks and cards.

        BM25 is the first retriever. A dense retriever can be merged later with
        reciprocal rank fusion without changing callers.
        """
        fts = _fts_query(query)
        if not fts:
            return []

        min_rank = _RELIABILITY_RANK.get(min_reliability or "D", 1)
        allowed = [level for level, rank in _RELIABILITY_RANK.items() if rank >= min_rank]
        allowed_sql = "(" + ",".join("?" for _ in allowed) + ")"

        chunk_sql = f"""
            SELECT
                'chunk' AS kind,
                CAST(c.id AS TEXT) AS id,
                COALESCE(NULLIF(c.heading, ''), d.title) AS title,
                snippet(chunks_fts, 0, '**', '**', '…', 28) AS text,
                s.id AS source_id,
                s.title AS source_title,
                s.kind AS source_kind,
                s.reliability AS reliability,
                s.access AS source_access,
                -bm25(chunks_fts) AS score,
                d.path AS path,
                c.page AS page
            FROM chunks_fts
            JOIN chunks c ON c.id = chunks_fts.rowid
            JOIN documents d ON d.id = c.document_id
            JOIN sources s ON s.id = d.source_id
            WHERE chunks_fts MATCH ?
              AND s.reliability IN {allowed_sql}
        """
        chunk_params: list[object] = [fts, *allowed]
        if source_kind is not None:
            chunk_sql += " AND s.kind = ?"
            chunk_params.append(source_kind)
        clause, clause_params = _access_clause("s.access", access)
        chunk_sql += clause
        chunk_params.extend(clause_params)
        chunk_sql += " ORDER BY score DESC LIMIT ?"
        chunk_params.append(limit)

        card_sql = f"""
            SELECT
                'card' AS kind,
                c.id AS id,
                c.title AS title,
                snippet(cards_fts, 1, '**', '**', '…', 28) AS text,
                c.source_id AS source_id,
                COALESCE(s.title, 'Curated card') AS source_title,
                s.kind AS source_kind,
                c.reliability AS reliability,
                COALESCE(s.access, 'free') AS source_access,
                -bm25(cards_fts) AS score,
                NULL AS path,
                NULL AS page
            FROM cards_fts
            JOIN cards c ON c.rowid = cards_fts.rowid
            LEFT JOIN sources s ON s.id = c.source_id
            WHERE cards_fts MATCH ?
              AND c.reliability IN {allowed_sql}
        """
        card_params: list[object] = [fts, *allowed]
        if source_kind is not None:
            card_sql += " AND s.kind = ?"
            card_params.append(source_kind)
        clause, clause_params = _access_clause("COALESCE(s.access, 'free')", access)
        card_sql += clause
        card_params.extend(clause_params)
        card_sql += " ORDER BY score DESC LIMIT ?"
        card_params.append(limit)

        hits: list[SearchHit] = []
        for row in self._conn.execute(chunk_sql, chunk_params):
            hits.append(self._hit(row))
        for row in self._conn.execute(card_sql, card_params):
            hits.append(self._hit(row))

        # Scores are comparable enough for a first lexical merge; a reranker
        # will replace this when embeddings are enabled.
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return hits[:limit]

    @staticmethod
    def _hit(row: sqlite3.Row) -> SearchHit:
        return SearchHit(
            kind=row["kind"],
            id=row["id"],
            title=row["title"] or "",
            text=row["text"] or "",
            source_id=row["source_id"],
            source_title=row["source_title"] or "",
            source_kind=row["source_kind"],
            reliability=row["reliability"],
            score=float(row["score"] or 0.0),
            source_access=row["source_access"],
            metadata={key: row[key] for key in ("path", "page") if key in row.keys() and row[key] is not None},
        )

    # ------------------------------------------------------------------ stats
    def stats(self) -> dict[str, int]:
        tables = ("sources", "documents", "chunks", "cards")
        counts = {}
        for table in tables:
            counts[table] = int(self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        return counts
