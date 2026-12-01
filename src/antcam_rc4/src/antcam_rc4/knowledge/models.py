"""Strict, serializable knowledge contracts for the machining knowledge base."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

SourceKind = Literal["book", "paper", "journal", "standard", "manual", "course", "dataset", "community", "note"]
Reliability = Literal["A", "B", "C", "D"]
Access = Literal["free", "open", "paywalled", "mixed", "unknown"]
CardKind = Literal["material", "tool", "operation", "rule", "parameter", "validation", "outcome"]


@dataclass(frozen=True, slots=True)
class Source:
    """Bibliographic provenance for one document or knowledge card.

    ``reliability`` is deliberately explicit: peer-reviewed/standard (A),
    manufacturer/manual (B), course/curated (C), community/anecdotal (D).
    """

    id: str
    title: str
    kind: SourceKind = "paper"
    authors: str = ""
    year: int | None = None
    publisher: str = ""
    doi: str = ""
    url: str = ""
    license: str = ""
    access: Access = "unknown"
    reliability: Reliability = "B"
    language: str = "en"
    notes: str = ""
    redistributable: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> Source:
        return cls(**{key: data[key] for key in cls.__dataclass_fields__ if key in data})


@dataclass(frozen=True, slots=True)
class Document:
    """One ingested file, deduplicated by content hash."""

    id: str
    source_id: str
    path: str
    sha256: str
    format: str
    title: str
    language: str
    ingested_at: str


@dataclass(frozen=True, slots=True)
class Chunk:
    """A searchable section of a document."""

    id: int | None
    document_id: str
    ordinal: int
    heading: str
    page: int | None
    text: str
    token_count: int


@dataclass(frozen=True, slots=True)
class Card:
    """A curated knowledge card: a rule, a material note, a parameter hint.

    Cards are the structured layer. They are searchable and carry a source and
    an explicit reliability, so an LLM can cite them instead of inventing.
    """

    id: str
    kind: CardKind
    title: str
    body: str
    source_id: str | None = None
    reliability: Reliability = "B"
    tags: tuple[str, ...] = ()
    data: dict = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict:
        return {
            **asdict(self),
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: dict) -> Card:
        return cls(
            id=data["id"],
            kind=data["kind"],
            title=data["title"],
            body=data["body"],
            source_id=data.get("source_id"),
            reliability=data.get("reliability", "B"),
            tags=tuple(data.get("tags", ())),
            data=dict(data.get("data", {})),
            created_at=data.get("created_at", ""),
        )


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One ranked retrieval result, with provenance and a snippet."""

    kind: Literal["chunk", "card"]
    id: str
    title: str
    text: str
    source_id: str | None
    source_title: str
    source_kind: str | None
    reliability: str | None
    score: float
    source_access: str | None = None
    metadata: dict = field(default_factory=dict)
