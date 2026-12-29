"""Tester les contrôles de la recette sans faire appel au moteur local."""

import contextlib
import http.client
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

from e2e import acceptance_client
from e2e import recette

BASE = {"name": recette.NAME, "path": f"/documents/{recette.FOLDER}", "id": "a"}
NAMES = {"reservation_salles.md", "equipement.csv", "cles.pdf"}
DOCS = {"documents": [{"name": name, "indexed": True} for name in NAMES]}
EXCERPTS = {
    1: "Pour la salle des Tilleuls, indiquez la référence LILAS-742.",
    2: "Les clés doivent être rendues le premier jour "
    "ouvré\n\nsuivant la manifestation, avant 10 heures.",
}


def stream(file, page, answer):
    source = {
        "affaire": "a",
        "source": file,
        "page": page,
        "excerpt": EXCERPTS.get(page, ""),
    }
    return [
        {"type": "retrieval", "probes": [{"mode": "hybrid"}]},
        {"type": "sources", "sources": [source]},
        {"type": "token", "text": answer},
        {"type": "verdict", "verdict": "APPROVED"},
        {"type": "done"},
    ]


class Acceptance(unittest.TestCase):
    def test_synthetic_documents_only(self):
        with tempfile.TemporaryDirectory() as name:
            root = pathlib.Path(name)
            folder = root / "data/corpus"
            folder.mkdir(parents=True)
            fixtures = root / "examples/recette-salles"
            fixtures.mkdir(parents=True)
            for path in (
                fixtures / "cles.pdf",
                fixtures / "equipement.csv",
                fixtures.parent / "reservation_salles.md",
            ):
                path.write_bytes(b"fixture")
            cfg = {"CORPUS_DIR": str(folder)}
            with mock.patch.object(recette, "ROOT", root):
                self.assertEqual(len(recette.prepare(cfg)), 3)
                original = folder / recette.FOLDER / "cles.pdf"
                original.write_bytes(b"keep")
                with self.assertRaises(RuntimeError):
                    recette.prepare(cfg)
                self.assertEqual(original.read_bytes(), b"keep")

    def test_force_ocr_only_when_reusing_a_base(self):
        for existing in (True, False):
            replies = (
                [{"affaires": [BASE]}] if existing else [{"affaires": []}, BASE]
            )
            request = mock.Mock(side_effect=[*replies, {"failed": []}, DOCS])
            with (
                self.subTest(existing=existing),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(recette.index_documents(request, NAMES), "a")
                path = "/affaires/a/rescan" + (
                    "?force=true" if existing else ""
                )
                request.assert_any_call("POST", path, admin=True)
                self.assertEqual(request.call_count, len(replies) + 2)

    def test_failed_rescan_rejects_an_older_index(self):
        request = mock.Mock(
            side_effect=[{"affaires": [BASE]}, {"failed": ["cles.pdf"]}, DOCS]
        )
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, r"cles\.pdf"):
                recette.index_documents(request, NAMES)
        request.assert_called_with(
            "POST", "/affaires/a/rescan?force=true", admin=True
        )

    def test_checks_every_answer_and_its_origin(self):
        examples = [
            "Tilleuls, 30 jours (reservation_salles.md)",
            "3 micros (equipement.csv)",
            "LILAS-742 (cles.pdf p. 1)",
            "Le premier jour ouvré avant 10 heures (cles.pdf page 2)",
        ]
        self.assertEqual(len(recette.QUESTIONS), len(examples))
        for index, (_, patterns, file, page) in enumerate(recette.QUESTIONS):
            events = stream(file, page, examples[index])
            with (
                self.subTest(file=file, page=page),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertTrue(
                    recette.check_answer(events, "a", patterns, file, page)
                )
                self.assertFalse(
                    recette.check_answer(events, "b", patterns, file, page)
                )
                self.assertFalse(
                    recette.check_answer(events[:-1], "a", patterns, file, page)
                )
                events[1]["sources"][0]["page"] = 42
                self.assertFalse(
                    recette.check_answer(events, "a", patterns, file, page)
                )

    def test_pdf_evidence_must_be_on_the_right_page(self):
        for _, patterns, file, page in recette.QUESTIONS[2:]:
            events = stream(file, page, f"{EXCERPTS[page]} ({file}, p. {page})")
            sources = events[1]["sources"]
            sources.append({**sources[0], "page": 3 - page})
            sources[0]["excerpt"] = EXCERPTS[3 - page]
            out = io.StringIO()
            with self.subTest(page=page), contextlib.redirect_stdout(out):
                self.assertFalse(
                    recette.check_answer(events, "a", patterns, file, page)
                )
                self.assertIn(
                    f"texte reconnu sur {file} p. {page}", out.getvalue()
                )

    def test_natural_phrasing_and_markdown(self):
        _, patterns, file, page = recette.QUESTIONS[3]
        for answer in (
            "Le **1er jour ouvré** suivant, avant "
            "**10 h 00** [Source: cles.pdf p.2].",
            "Le premier jour ouvré, avant dix "
            "heures (page 2 du fichier « cles.pdf »).",
            "Le premier jour ouvré avant 10:00 (« cles.pdf », page 2).",
        ):
            with (
                self.subTest(answer=answer),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                events = stream(file, page, answer)
                self.assertTrue(
                    recette.check_answer(events, "a", patterns, file, page)
                )

    def test_incorrect_deadline_or_citation_fails_despite_approval(self):
        _, patterns, file, page = recette.QUESTIONS[3]
        for fragment in (
            "après 10 heures (cles.pdf p. 2)",
            "avant 10h30 (cles.pdf p. 2)",
            "avant 10 h (cles.pdf p. 1, autre.pdf p. 2)",
            "avant 10 h (autre.pdf p. 2, cles.pdf p. 1)",
            "avant 10 h (anciennes-cles.pdf p. 2)",
        ):
            with (
                self.subTest(fragment=fragment),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                events = stream(file, page, "Le premier jour ouvré " + fragment)
                self.assertFalse(
                    recette.check_answer(events, "a", patterns, file, page)
                )


class ClientTests(unittest.TestCase):
    def setUp(self):
        self.client = acceptance_client.Client(
            9000, "admin-demo", "reader-demo"
        )

    @mock.patch.object(http.client, "HTTPConnection")
    def test_chat_uses_reader_and_keeps_revised_answer(self, connect):
        events = stream("note.md", None, "première version")
        events.insert(3, {"type": "revised", "text": "version corrigée"})
        response = mock.MagicMock(status=200)
        response.__iter__.return_value = [
            json.dumps(event).encode() + b"\n" for event in events
        ]
        connection = connect.return_value
        connection.getresponse.return_value = response
        answer = acceptance_client.Answer.from_events(
            self.client.chat({"message": "Exemple"})
        )
        self.assertTrue(answer.hybrid and answer.complete)
        self.assertEqual(answer.text, "version corrigée")
        self.assertEqual(answer.verdict, "APPROVED")
        connect.assert_called_once_with("127.0.0.1", 9000, timeout=600)
        method, path, _, headers = connection.request.call_args.args
        self.assertEqual((method, path), ("POST", "/chat"))
        self.assertEqual(headers["Authorization"], "Bearer reader-demo")
        connection.close.assert_called_once()

    @mock.patch.object(http.client, "HTTPConnection")
    def test_admin_request_closes_connection_even_on_error(self, connect):
        connection = connect.return_value
        response = connection.getresponse.return_value
        response.status = 403
        with self.assertRaisesRegex(RuntimeError, "HTTP 403") as error:
            self.client.request("POST", "/affaires", admin=True)
        headers = connection.request.call_args.args[-1]
        self.assertEqual(headers["Authorization"], "Bearer admin-demo")
        self.assertNotIn("admin-demo", repr(self.client))
        self.assertNotIn("admin-demo", str(error.exception))
        connection.close.assert_called_once()
        response.read.assert_not_called()

    def test_stream_error_wins_over_following_events(self):
        events = stream("note.md", None, "réponse")
        events.insert(3, {"type": "error", "text": "moteur indisponible"})
        with self.assertRaisesRegex(RuntimeError, "moteur indisponible"):
            acceptance_client.Answer.from_events(events)
