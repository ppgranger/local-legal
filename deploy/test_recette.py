"""Tester les contrôles de la recette sans faire appel au moteur local."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from e2e import recette

BASE = {"name": recette.NAME, "path": f"/documents/{recette.FOLDER}", "id": "a"}
NAMES = {"reservation_salles.md", "equipement.csv", "cles.pdf"}
DOCS = {"documents": [{"name": name, "indexed": True} for name in NAMES]}
EXCERPTS = {
    1: "Pour la salle des Tilleuls, indiquez la référence LILAS-742.",
    2: "Les clés doivent être rendues le premier jour ouvré\n\nsuivant la manifestation, avant 10 heures.",
}


def stream(file, page, answer):
    source = {"affaire": "a", "source": file, "page": page, "excerpt": EXCERPTS.get(page, "")}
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
            root = Path(name)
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
            with patch.object(recette, "ROOT", root):
                self.assertEqual(len(recette.prepare(cfg)), 3)
                original = folder / recette.FOLDER / "cles.pdf"
                original.write_bytes(b"keep")
                with self.assertRaises(RuntimeError):
                    recette.prepare(cfg)
                self.assertEqual(original.read_bytes(), b"keep")

    def test_force_ocr_only_when_reusing_a_base(self):
        for existing in (True, False):
            replies = [{"affaires": [BASE]}] if existing else [{"affaires": []}, BASE]
            request = Mock(side_effect=[*replies, {"failed": []}, DOCS])
            with self.subTest(existing=existing), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(recette.index_documents(request, NAMES), "a")
                path = "/affaires/a/rescan" + ("?force=true" if existing else "")
                request.assert_any_call("POST", path, admin=True)
                self.assertEqual(request.call_count, len(replies) + 2)

    def test_failed_rescan_rejects_an_older_index(self):
        request = Mock(side_effect=[{"affaires": [BASE]}, {"failed": ["cles.pdf"]}, DOCS])
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, r"cles\.pdf"):
                recette.index_documents(request, NAMES)
        request.assert_called_with("POST", "/affaires/a/rescan?force=true", admin=True)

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
            with self.subTest(file=file, page=page), contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(recette.check_answer(events, "a", patterns, file, page))
                self.assertFalse(recette.check_answer(events, "b", patterns, file, page))
                self.assertFalse(recette.check_answer(events[:-1], "a", patterns, file, page))
                events[1]["sources"][0]["page"] = 42
                self.assertFalse(recette.check_answer(events, "a", patterns, file, page))

    def test_pdf_evidence_must_be_on_the_right_page(self):
        for _, patterns, file, page in recette.QUESTIONS[2:]:
            events = stream(file, page, f"{EXCERPTS[page]} ({file}, p. {page})")
            sources = events[1]["sources"]
            sources.append({**sources[0], "page": 3 - page})
            sources[0]["excerpt"] = EXCERPTS[3 - page]
            out = io.StringIO()
            with self.subTest(page=page), contextlib.redirect_stdout(out):
                self.assertFalse(recette.check_answer(events, "a", patterns, file, page))
                self.assertIn(f"texte reconnu sur {file} p. {page}", out.getvalue())

    def test_natural_phrasing_and_markdown(self):
        _, patterns, file, page = recette.QUESTIONS[3]
        for answer in (
            "Le **1er jour ouvré** suivant, avant **10 h 00** [Source: cles.pdf p.2].",
            "Le premier jour ouvré, avant dix heures (page 2 du fichier « cles.pdf »).",
            "Le premier jour ouvré avant 10:00 (« cles.pdf », page 2).",
        ):
            with self.subTest(answer=answer), contextlib.redirect_stdout(io.StringIO()):
                events = stream(file, page, answer)
                self.assertTrue(recette.check_answer(events, "a", patterns, file, page))

    def test_incorrect_deadline_or_citation_fails_despite_approval(self):
        _, patterns, file, page = recette.QUESTIONS[3]
        for fragment in (
            "après 10 heures (cles.pdf p. 2)",
            "avant 10h30 (cles.pdf p. 2)",
            "avant 10 h (cles.pdf p. 1, autre.pdf p. 2)",
            "avant 10 h (autre.pdf p. 2, cles.pdf p. 1)",
            "avant 10 h (anciennes-cles.pdf p. 2)",
        ):
            with self.subTest(fragment=fragment), contextlib.redirect_stdout(io.StringIO()):
                events = stream(file, page, "Le premier jour ouvré " + fragment)
                self.assertFalse(recette.check_answer(events, "a", patterns, file, page))
