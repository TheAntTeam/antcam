"""Tests for the machining knowledge base MVP."""

from __future__ import annotations

from pathlib import Path

from antcam_rc4.knowledge.ingest import chunk_text, ingest_path
from antcam_rc4.knowledge.models import Card, Source
from antcam_rc4.knowledge.store import KnowledgeStore


def _source(source_id: str = "test_source") -> Source:
    return Source(
        id=source_id,
        title="Test machining source",
        kind="paper",
        authors="Test",
        year=2024,
        reliability="A",
        license="CC-BY-4.0",
        access="free",
    )


def test_ingest_search_and_stats(tmp_path: Path) -> None:
    db = tmp_path / "kb.db"
    doc = tmp_path / "note.md"
    doc.write_text(
        "# Aluminium\n\n"
        "Aluminium 6061 needs sharp tools and good chip evacuation. "
        "Climb cutting and air blast help avoid built-up edge.\n\n"
        "# Plastics\n\n"
        "PMMA can melt when the feed is too low or the cutter dwells.\n",
        encoding="utf-8",
    )

    with KnowledgeStore(db) as store:
        store.add_source(_source())
        result = ingest_path(store, doc, source_id="test_source")
        assert result.chunks > 0
        assert not result.skipped

        hits = store.search("aluminium chip evacuation")
        assert hits
        assert any("Aluminium" in hit.title or "Aluminium" in hit.text for hit in hits)

        stats = store.stats()
        assert stats["sources"] == 1
        assert stats["documents"] == 1
        assert stats["chunks"] == result.chunks

        # Same content hash: no duplicate document.
        again = ingest_path(store, doc, source_id="test_source")
        assert again.skipped
        assert store.stats()["documents"] == 1


def test_cards_are_searchable(tmp_path: Path) -> None:
    db = tmp_path / "kb.db"
    card = Card(
        id="card_test",
        kind="material",
        title="Aluminium chip evacuation",
        body="Use sharp polished cutters, climb cutting and air blast for 6061 aluminium.",
        source_id=None,
        reliability="A",
        tags=("aluminium", "chip-evacuation"),
    )
    with KnowledgeStore(db) as store:
        store.add_card(card)
        hits = store.search("aluminium chip evacuation")
        assert hits
        assert hits[0].kind == "card"
        assert hits[0].source_title == "Curated card"


def test_access_filter_excludes_paywalled_sources(tmp_path: Path) -> None:
    db = tmp_path / "kb.db"
    free = tmp_path / "free.md"
    paid = tmp_path / "paid.md"
    free.write_text("aluminium chip evacuation with air blast", encoding="utf-8")
    paid.write_text("aluminium chip evacuation in a paywalled book", encoding="utf-8")

    paid_source = Source(
        id="paid_source",
        title="Paywalled book",
        kind="book",
        reliability="A",
        license="copyright",
        access="paywalled",
    )
    with KnowledgeStore(db) as store:
        store.add_source(_source())
        store.add_source(paid_source)
        ingest_path(store, free, source_id="test_source")
        ingest_path(store, paid, source_id="paid_source")

        free_hits = store.search("aluminium chip evacuation", access="free")
        assert free_hits
        assert all(hit.source_access in {"free", "open"} for hit in free_hits)
        assert all(hit.source_id == "test_source" for hit in free_hits)

        all_hits = store.search("aluminium chip evacuation")
        assert {hit.source_id for hit in all_hits} >= {"test_source", "paid_source"}

        assert [source.id for source in store.list_sources(access="free")] == ["test_source"]


def test_chunk_text_keeps_sections_and_limits_size() -> None:
    text = "# Section A\n\n" + ("word " * 200) + "\n\n# Section B\n\nshort paragraph"
    chunks = chunk_text(text, max_chars=300, overlap_chars=40)
    assert chunks
    assert all(len(chunk) <= 340 for _heading, chunk in chunks)
    assert any(heading == "Section A" for heading, _ in chunks)
