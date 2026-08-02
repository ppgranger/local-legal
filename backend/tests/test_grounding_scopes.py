"""Contrat de grounding entre le frontend et /chat.

Le frontend n'envoie qu'une liste d'identifiants dans `affaires` : de vrais ids
d'affaire, plus des sentinelles pour les sources externes. Ces tests figent le
décodage — c'est la frontière où une entrée client devient un paramètre de
requête vers local-legal-ref.
"""

import app


def test_bare_sentinel_searches_everything():
    assert app._parse_legalref_scope(app.LEGALREF_GROUNDING) == {}


def test_fond_scope_is_decoded():
    assert app._parse_legalref_scope("__legalref__|fond|CASS") == {"fond": "CASS"}


def test_code_scope_keeps_spaces_and_accents():
    assert app._parse_legalref_scope("__legalref__|code|Code de procédure pénale") == {
        "code": "Code de procédure pénale"
    }


def test_unknown_axis_is_ignored_not_forwarded():
    """Seuls `fond` et `code` sont acceptés : un client ne doit pas pouvoir
    injecter un paramètre arbitraire dans l'appel à local-legal-ref."""
    assert app._parse_legalref_scope("__legalref__|limit|99999") == {}
    assert app._parse_legalref_scope("__legalref__|mode|vector") == {}


def test_malformed_entry_degrades_to_full_search():
    assert app._parse_legalref_scope("__legalref__|fond") == {}
    assert app._parse_legalref_scope("__legalref__|") == {}
