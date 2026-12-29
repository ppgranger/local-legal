"""Vérifie les fonctions de préparation de la recherche hybride."""

import rag


def test_vec_format():
    assert rag._vec([0.1, 0.2, 0.3]) == "[0.1,0.2,0.3]"


def test_vec_casts_ints_to_float():
    assert rag._vec([1, 2]) == "[1.0,2.0]"


def test_vec_empty():
    assert rag._vec([]) == "[]"
