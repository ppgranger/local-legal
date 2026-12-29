"""Contrats des données partagées entre recherche, rédaction et contrôle."""

import dataclasses
from typing import NotRequired, TypedDict

type Message = dict[str, str]
type Event = dict[str, object]


class Attachment(TypedDict):
    """Texte extrait d’une pièce, conservé dans son fil privé."""

    id: str
    name: str
    size: int
    text: str
    offsets: list[int] | None


class Source(TypedDict):
    """Passage retenu et métadonnées nécessaires pour retrouver l’original."""

    source: str
    excerpt: str
    affaire: NotRequired[str]
    page: NotRequired[int | None]
    score: NotRequired[float]
    kind: NotRequired[str]
    url: NotRequired[str]
    title: NotRequired[str]
    provider: NotRequired[str]
    form_url: NotRequired[str]
    document_url: NotRequired[str]


class SearchResult(TypedDict):
    """Résultat de recherche locale, y compris le mode de repli éventuel."""

    mode: str
    sources: list[Source]


class Issue(TypedDict):
    """Point relevé par le contrôle automatique."""

    severity: str
    claim: str
    problem: str


class Audit(TypedDict):
    """Verdict interprété et état de validité de la réponse du vérificateur."""

    ok: bool
    verdict: str
    issues: list[Issue]
    confidence: float | None


@dataclasses.dataclass(frozen=True)
class Evidence:
    """Passages obtenus et bilan d’une recherche, y compris en cas d’échec."""

    sources: list[Source]
    probe: dict[str, str | int]
    warning: str | None = None


@dataclasses.dataclass(frozen=True)
class Prompt:
    """Messages du modèle, extraits du contrôle et pièces à citer."""

    messages: list[Message]
    extracts: str
    attached: list[Source]
    partial: bool
