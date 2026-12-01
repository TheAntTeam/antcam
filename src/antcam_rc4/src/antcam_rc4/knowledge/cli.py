"""CLI for the AntCAM machining knowledge base.

Examples:
    python -m antcam_rc4.knowledge.cli init
    python -m antcam_rc4.knowledge.cli import-seed
    python -m antcam_rc4.knowledge.cli ingest manual.pdf --source-id sandvik_metal_cutting_technology
    python -m antcam_rc4.knowledge.cli search "aluminium 6061 chip evacuation"
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from antcam_rc4.knowledge.ingest import ingest_directory, ingest_path
from antcam_rc4.knowledge.models import Card, Source
from antcam_rc4.knowledge.store import KnowledgeStore

_PACKAGE_DIR = Path(__file__).parent
_SEED_SOURCES = _PACKAGE_DIR / "seed_sources.json"
_SEED_CARDS = _PACKAGE_DIR / "seed_cards.json"


def default_db_path() -> Path:
    env = os.environ.get("ANTCAM_KB_DB")
    if env:
        return Path(env)
    return Path.home() / ".antcam" / "knowledge.db"


def _open(args: argparse.Namespace) -> KnowledgeStore:
    return KnowledgeStore(args.db)


def _load_json(path: Path):
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def _print_hits(hits) -> None:
    if not hits:
        print("No results.")
        return
    for index, hit in enumerate(hits, start=1):
        print(f"\n[{index}] {hit.kind} · score={hit.score:.3f} · {hit.title}")
        print(f"    source: {hit.source_title} ({hit.source_kind or 'n/a'}, reliability {hit.reliability or 'n/a'})")
        if hit.metadata:
            print(f"    meta: {hit.metadata}")
        print(f"    {hit.text}")


def cmd_init(args: argparse.Namespace) -> int:
    with _open(args):
        pass
    print(f"Initialized knowledge base: {args.db}")
    return 0


def cmd_import_seed(args: argparse.Namespace) -> int:
    sources = [Source.from_dict(item) for item in _load_json(_SEED_SOURCES)]
    cards = [Card.from_dict(item) for item in _load_json(_SEED_CARDS)]
    with _open(args) as store:
        source_count = store.import_sources(sources)
        card_count = store.import_cards(cards)
        print(f"Imported {source_count} sources and {card_count} cards into {args.db}")
    return 0


def cmd_add_source(args: argparse.Namespace) -> int:
    source = Source(
        id=args.id,
        title=args.title,
        kind=args.kind,
        authors=args.authors,
        year=args.year,
        publisher=args.publisher,
        doi=args.doi,
        url=args.url,
        license=args.license,
        access=args.access,
        reliability=args.reliability,
        language=args.language,
        notes=args.notes,
        redistributable=args.redistributable,
    )
    with _open(args) as store:
        store.add_source(source)
    print(f"Added source: {source.id}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    with _open(args) as store:
        path = Path(args.path)
        if path.is_dir():
            results = ingest_directory(
                store,
                path,
                source_id=args.source_id,
                language=args.language,
                max_chars=args.max_chars,
                overlap_chars=args.overlap_chars,
            )
        else:
            results = [
                ingest_path(
                    store,
                    path,
                    source_id=args.source_id,
                    language=args.language,
                    max_chars=args.max_chars,
                    overlap_chars=args.overlap_chars,
                )
            ]
    for result in results:
        state = "skipped (duplicate)" if result.skipped else f"{result.chunks} chunks"
        print(f"{result.path}: {state}")
    return 0


def cmd_add_card(args: argparse.Namespace) -> int:
    payload = _load_json(Path(args.file))
    items = payload if isinstance(payload, list) else [payload]
    cards = [Card.from_dict(item) for item in items]
    with _open(args) as store:
        store.import_cards(cards)
    print(f"Added {len(cards)} cards")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    with _open(args) as store:
        hits = store.search(
            args.query,
            limit=args.limit,
            source_kind=args.source_kind,
            min_reliability=args.min_reliability,
            access=args.access,
        )
    _print_hits(hits)
    return 0


def cmd_list_sources(args: argparse.Namespace) -> int:
    with _open(args) as store:
        sources = store.list_sources(access=args.access)
    for source in sources:
        print(f"{source.id:40s} {source.reliability} {source.kind:9s} {source.year or '----'} {source.title}")
    print(f"\n{len(sources)} sources")
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    with _open(args) as store:
        stats = store.stats()
    for key, value in stats.items():
        print(f"{key:12s} {value}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="antcam-kb", description="AntCAM machining knowledge base")
    parser.add_argument("--db", type=Path, default=default_db_path(), help="SQLite database path")
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="create the database")
    init.set_defaults(func=cmd_init)

    seed = sub.add_parser("import-seed", help="import bundled source catalog and curated cards")
    seed.set_defaults(func=cmd_import_seed)

    add_source = sub.add_parser("add-source", help="add one bibliographic source")
    add_source.add_argument("--id", required=True)
    add_source.add_argument("--title", required=True)
    add_source.add_argument("--kind", default="paper")
    add_source.add_argument("--authors", default="")
    add_source.add_argument("--year", type=int)
    add_source.add_argument("--publisher", default="")
    add_source.add_argument("--doi", default="")
    add_source.add_argument("--url", default="")
    add_source.add_argument("--license", default="")
    add_source.add_argument("--access", default="unknown", choices=["free", "open", "paywalled", "mixed", "unknown"])
    add_source.add_argument("--reliability", default="B", choices=["A", "B", "C", "D"])
    add_source.add_argument("--language", default="en")
    add_source.add_argument("--notes", default="")
    add_source.add_argument("--redistributable", action="store_true")
    add_source.set_defaults(func=cmd_add_source)

    ingest = sub.add_parser("ingest", help="ingest a file or directory")
    ingest.add_argument("path")
    ingest.add_argument("--source-id", required=True)
    ingest.add_argument("--language", default="en")
    ingest.add_argument("--max-chars", type=int, default=1400)
    ingest.add_argument("--overlap-chars", type=int, default=160)
    ingest.set_defaults(func=cmd_ingest)

    add_card = sub.add_parser("add-card", help="import cards from a JSON file")
    add_card.add_argument("file")
    add_card.set_defaults(func=cmd_add_card)

    search = sub.add_parser("search", help="search documents and cards")
    search.add_argument("query")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--source-kind", default=None)
    search.add_argument("--min-reliability", default=None, choices=["A", "B", "C", "D"])
    search.add_argument("--access", default=None, choices=["free", "open", "paywalled", "mixed", "unknown"])
    search.set_defaults(func=cmd_search)

    sources = sub.add_parser("list-sources", help="list the source catalog")
    sources.add_argument("--access", default=None, choices=["free", "open", "paywalled", "mixed", "unknown"])
    sources.set_defaults(func=cmd_list_sources)

    stats = sub.add_parser("stats", help="show knowledge-base counts")
    stats.set_defaults(func=cmd_stats)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
