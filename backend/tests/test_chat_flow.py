"""Contrats du flux injecté, sans transport, stockage ni moteur de rédaction."""

from collections.abc import AsyncIterator
from unittest import mock

import pytest

import chat_flow
import chat_types


class _Context:
    """Contexte minimal indépendant de la sélection des bases de production."""

    question = "Quelle salle ?"
    attachment = None

    def build(self, sources: list[chat_types.Source]) -> chat_types.Prompt:
        """Prépare une question depuis les seuls extraits du test."""
        extracts = "\n".join(source["excerpt"] for source in sources)
        return chat_types.Prompt(
            [{"role": "user", "content": extracts}], extracts, [], False
        )


async def _catalogue() -> chat_types.Evidence:
    return chat_types.Evidence(
        [{"source": "salles.md", "excerpt": "Salle des Tilleuls"}],
        {"kind": "catalogue", "count": 1},
    )


_SEARCH = chat_flow.Search(
    "catalogue", "Recherche dans le catalogue", _catalogue
)


async def test_custom_source_and_review_limit() -> None:
    """Un nouveau moteur peut intervenir sans dépendre de l’API FastAPI."""

    async def draft(
        messages: list[chat_types.Message],
    ) -> AsyncIterator[str]:
        assert messages[-1]["content"] == "Salle des Tilleuls"
        yield "Salle de réunion"

    control = mock.AsyncMock(
        return_value={"ok": True, "verdict": "REVISE", "issues": []}
    )
    correction = mock.AsyncMock(return_value="Salle des Tilleuls (salles.md)")
    save = mock.AsyncMock(return_value=None)
    flow = chat_flow.Flow(
        searches=[_SEARCH],
        prompt=_Context(),
        draft=draft,
        review=chat_flow.Review(control, correction, limit=1),
        save=save,
        fallback="Aucune salle.",
    )
    events = [event async for event in flow.events()]
    assert events[0]["step"] == "catalogue"
    assert events[-1] == {"type": "done"}
    correction.assert_awaited_once()
    assert control.await_count == 2
    save.assert_awaited_once()
    assert save.await_args is not None
    answer = save.await_args.args[0]
    assert answer.text == correction.return_value
    assert answer.verdict["verdict"] == "REVISE"
    assert answer.verdict["revised"]
    assert answer.warnings == [events[-2]["text"]]


async def test_no_evidence_skips_generation_and_review() -> None:
    """Une recherche vide ne doit déclencher aucun appel modèle."""
    draft = mock.Mock(side_effect=AssertionError("Rédaction inattendue"))
    review = mock.Mock(side_effect=AssertionError("Contrôle inattendu"))
    flow = chat_flow.Flow(
        searches=[],
        prompt=_Context(),
        draft=draft,
        review=chat_flow.Review(review, review, limit=1),
        fallback="Aucune salle.",
    )
    events = [event async for event in flow.events()]
    assert events[-2] == {"type": "token", "text": "Aucune salle."}
    draft.assert_not_called()
    review.assert_not_called()


async def test_interrupted_stream_does_not_save() -> None:
    """Une interruption ne laisse aucune réponse incomplète dans le fil."""

    async def draft(
        messages: list[chat_types.Message],
    ) -> AsyncIterator[str]:
        yield "Salle"
        raise ValueError("Flux interrompu")

    save = mock.AsyncMock(return_value=None)
    flow = chat_flow.Flow(
        [_SEARCH], _Context(), draft, "Aucune salle.", save=save
    )
    with pytest.raises(ValueError, match="Flux interrompu"):
        _ = [event async for event in flow.events()]
    save.assert_not_awaited()
