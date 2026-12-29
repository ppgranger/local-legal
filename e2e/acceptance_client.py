"""Client local de recette et lecture des événements publics de réponse."""

from __future__ import annotations

import contextlib
import dataclasses
import http.client
import json
import typing
from collections.abc import Iterator, Mapping, Sequence


class Source(typing.TypedDict, total=False):
    """Référence reçue dans les résultats de recherche et les réponses."""

    affaire: str
    source: str
    excerpt: str
    page: int | None


class Document(typing.TypedDict):
    """État de traitement d’un fichier de recette."""

    name: str
    indexed: bool


class Payload(typing.TypedDict, total=False):
    """Champs exploités par les contrôles de disponibilité et d’indexation."""

    status: str
    chat_model: str
    embed_model: str
    verify_model: str | None
    affaires: list[dict[str, str]]
    id: str
    path: str
    documents: list[Document]
    failed: list[str]
    mode: str
    sources: list[Source]


class Event(typing.TypedDict, total=False):
    """Partie du flux NDJSON exploitée pour contrôler la réponse finale."""

    type: str
    text: str
    sources: list[Source]
    probes: list[dict[str, str]]
    verdict: str


@dataclasses.dataclass
class Answer:
    """Réponse reconstituée après les corrections éventuelles du modèle."""

    text: str = ""
    sources: list[Source] = dataclasses.field(default_factory=list)
    verdict: str | None = None
    hybrid: bool = False
    complete: bool = False

    @classmethod
    def from_events(cls, events: Sequence[Event]) -> Answer:
        """Relit les événements dans leur ordre d’émission.

        Args:
            events: Événements NDJSON reçus pour une seule question.

        Returns:
            Dernière version du texte et justificatifs fournis par le serveur.

        Raises:
            RuntimeError: Le moteur a signalé un échec pendant la génération.
        """
        answer = cls()
        for event in events:
            kind = event["type"]
            if kind == "error":
                raise RuntimeError(event["text"])
            if kind == "token":
                answer.text += event["text"]
            elif kind == "revised":
                answer.text = event["text"]
            elif kind == "sources":
                answer.sources = event["sources"]
            elif kind == "retrieval":
                answer.hybrid = any(
                    p.get("mode") == "hybrid" for p in event["probes"]
                )
            elif kind == "verdict":
                answer.verdict = event["verdict"]
        answer.complete = bool(events) and events[-1]["type"] == "done"
        return answer


@dataclasses.dataclass(frozen=True)
class Client:
    """Interroge uniquement le serveur de recette de la machine locale."""

    port: int
    admin_key: str = dataclasses.field(repr=False)
    reader_key: str = dataclasses.field(repr=False)

    @classmethod
    def from_config(cls, cfg: Mapping[str, str]) -> Client:
        """Charge les clés de recette sans les afficher."""
        return cls(
            int(cfg["APP_PORT"]),
            cfg["LOCAL_LEGAL_ADMIN_TOKEN"],
            cfg["LOCAL_LEGAL_USER_TOKEN"],
        )

    @contextlib.contextmanager
    def _response(
        self,
        method: str,
        path: str,
        body: dict[str, object] | None,
        *,
        admin: bool,
        expected: Sequence[int],
    ) -> Iterator[http.client.HTTPResponse]:
        token = self.admin_key if admin else self.reader_key
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=600)
        try:
            data = json.dumps(body) if body is not None else None
            client.request(method, path, data, headers)
            response = client.getresponse()
            if response.status not in expected:
                raise RuntimeError(f"{method} {path} — HTTP {response.status}")
            yield response
        finally:
            client.close()

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, object] | None = None,
        *,
        admin: bool = False,
        expected: Sequence[int] = (200, 201),
    ) -> Payload:
        """Vérifie le statut attendu avant de lire l’objet JSON."""
        with self._response(
            method,
            path,
            body,
            admin=admin,
            expected=expected,
        ) as response:
            payload = json.load(response)
            if not isinstance(payload, dict):
                raise RuntimeError(f"{method} {path} — objet JSON attendu.")
            return typing.cast(Payload, payload)

    def chat(self, query: dict[str, object]) -> list[Event]:
        """Envoie une question en tant que lecteur et lit le flux NDJSON."""
        with self._response(
            "POST",
            "/chat",
            query,
            admin=False,
            expected=(200,),
        ) as response:
            events: list[Event] = []
            for line in response:
                if not line.strip():
                    continue
                event = json.loads(line)
                if not isinstance(event, dict) or not isinstance(
                    event.get("type"), str
                ):
                    raise RuntimeError("Événement de réponse invalide.")
                events.append(typing.cast(Event, event))
            return events
