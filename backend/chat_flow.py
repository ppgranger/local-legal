"""Orchestre un échange sans serveur HTTP ni accès direct à la base."""

import asyncio
import dataclasses
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

import chat_types
import chat_utils

type Stream = AsyncIterator[chat_types.Event]
type Draft = Callable[[list[chat_types.Message]], AsyncIterator[str]]
type Check = Callable[[str, str, str], Awaitable[chat_types.Audit]]
type Revise = Callable[
    [str, str, str, list[chat_types.Issue]], Awaitable[str | None]
]


class ContextBuilder(Protocol):
    """Contexte minimal requis par le flux indépendant des sources."""

    @property
    def question(self) -> str:
        """Retourne la question telle qu’elle sera vérifiée."""
        ...

    @property
    def attachment(self) -> chat_types.Attachment | None:
        """Signale une pièce à traiter même en l’absence de base."""
        ...

    def build(self, sources: list[chat_types.Source]) -> chat_types.Prompt:
        """Assemble le contexte de rédaction et les extraits de contrôle."""
        ...


def _status(step: str, text: str) -> chat_types.Event:
    return {"type": "status", "text": text, "step": step}


@dataclasses.dataclass(frozen=True)
class Search:
    """Recherche différée annoncée au navigateur avant sa mise en œuvre."""

    step: str
    label: str
    run: Callable[[], Awaitable[chat_types.Evidence]]


@dataclasses.dataclass
class Answer:
    """État d’un seul échange, également utilisé pour son enregistrement."""

    text: str = ""
    sources: list[chat_types.Source] = dataclasses.field(default_factory=list)
    probes: list[dict[str, str | int]] = dataclasses.field(default_factory=list)
    warnings: list[str] = dataclasses.field(default_factory=list)
    verdict: chat_types.Event | None = None

    def include(self, evidence: chat_types.Evidence) -> None:
        """Conserve aussi le bilan d’une recherche sans résultat."""
        self.sources.extend(evidence.sources)
        self.probes.append(evidence.probe)
        if evidence.warning:
            self.warnings.append(evidence.warning)

    def attach(self, prompt: chat_types.Prompt) -> None:
        """Place en tête les extraits effectivement fournis au modèle."""
        if not prompt.attached:
            return
        self.sources[:0] = prompt.attached
        self.probes.insert(
            0,
            {
                "kind": "attachment",
                "count": len(prompt.attached),
                "partial": prompt.partial,
            },
        )
        if prompt.partial:
            self.warnings.append(
                "Document long. La réponse repose sur une sélection de "
                "passages de la pièce jointe. Précisez votre question pour "
                "cibler une autre partie."
            )

    def conclude(
        self, audit: chat_types.Audit, revisions: int
    ) -> chat_types.Event:
        """Exclut du verdict public les champs internes du vérificateur."""
        if not audit["ok"]:
            self.warnings.append(
                "Vérification automatique indisponible. "
                "Contrôlez les documents originaux."
            )
        elif audit["verdict"] != "APPROVED":
            self.warnings.append(
                "La réponse n’a pas été entièrement validée. "
                "Vérifiez-la avant utilisation."
            )
        self.verdict = {
            "type": "verdict",
            "verdict": audit["verdict"],
            "revised": revisions > 0,
            "issues": audit["issues"][:8],
        }
        return self.verdict


@dataclasses.dataclass(frozen=True)
class Review:
    """Politique de correction bornée avec contrôle de chaque version."""

    check: Check
    revise: Revise
    limit: int

    async def run(self, question: str, extracts: str, answer: Answer) -> Stream:
        """Émet le verdict de la dernière version réellement diffusée."""
        yield _status("verify", "Vérification des sources…")
        audit = await self.check(question, extracts, answer.text)
        revisions = 0
        while (
            audit["ok"]
            and audit["verdict"] == "REVISE"
            and revisions < self.limit
        ):
            yield _status("revise", "Correction de la réponse…")
            revised = await self.revise(
                question, extracts, answer.text, audit["issues"][:5]
            )
            if not revised:
                break
            answer.text = revised
            revisions += 1
            yield {"type": "revised", "text": revised}
            yield _status("verify2", "Nouvelle vérification…")
            audit = await self.check(question, extracts, answer.text)
        yield answer.conclude(audit, revisions)


@dataclasses.dataclass(frozen=True)
class Flow:
    """Diffuse les étapes du tour dans l’ordre du contrat de conversation.

    Une recherche supplémentaire peut être fournie dans « searches ». Les
    rôles de rédaction, de contrôle et de sauvegarde sont indépendants.
    """

    searches: list[Search]
    prompt: ContextBuilder
    draft: Draft
    fallback: str
    review: Review | None = None
    save: Callable[[Answer], Awaitable[chat_types.Event | None]] | None = None

    async def _compose(
        self, prompt: chat_types.Prompt, answer: Answer
    ) -> Stream:
        yield _status("draft", "Rédaction…")
        parts = []
        async for token in self.draft(prompt.messages):
            parts.append(token)
            yield {"type": "token", "text": token}
        answer.text = "".join(parts).strip()
        if not answer.text:
            raise ValueError("Réponse vide")
        if self.review:
            async for event in self.review.run(
                self.prompt.question, prompt.extracts, answer
            ):
                yield event
        warning = chat_utils.uncited_answer_warning(
            answer.text, [s["source"] for s in answer.sources]
        )
        if warning:
            answer.warnings.append(warning)
        link = chat_utils.form_link(answer.text, answer.sources)
        if link:
            answer.text += link
            yield {"type": "token", "text": link}

    async def events(self) -> Stream:
        """Diffuse les résultats et ne persiste que les échanges achevés."""
        answer = Answer()
        for search in self.searches:
            yield _status(search.step, search.label)
            answer.include(await search.run())
        prompt = None
        if self.prompt.attachment:
            yield _status("attachment", "Analyse de la pièce jointe…")
        if answer.sources or self.prompt.attachment:
            prompt = await asyncio.to_thread(self.prompt.build, answer.sources)
            answer.attach(prompt)
        yield {"type": "retrieval", "probes": answer.probes}
        yield {"type": "sources", "sources": answer.sources}
        if answer.sources and prompt:
            async for event in self._compose(prompt, answer):
                yield event
        else:
            answer.text = self.fallback
            yield {"type": "token", "text": answer.text}
        for warning in answer.warnings:
            yield {"type": "warning", "text": warning}
        if self.save:
            status = await self.save(answer)
            if status:
                yield status
        yield {"type": "done"}
