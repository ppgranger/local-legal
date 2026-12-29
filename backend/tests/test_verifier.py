"""Teste la lecture des verdicts du vérificateur hors ligne."""

import verifier


def test_parses_clean_approved():
    v = verifier.parse_verdict(
        '{"verdict": "APPROVED", "confidence": 0.9, "issues": []}'
    )
    assert v["verdict"] == "APPROVED"
    assert v["issues"] == []
    assert v["ok"] is True


def test_parses_revise_with_issues():
    raw = (
        '{"verdict":"REVISE","confidence":0.4,'
        '"issues":[{"severity":"major","claim":"X","problem":"non étayé"}]}'
    )
    v = verifier.parse_verdict(raw)
    assert v["verdict"] == "REVISE"
    assert v["issues"][0]["severity"] == "major"


def test_tolerates_code_fences_and_prose():
    raw = (
        'Voici le verdict :\n```json\n{"verdict":"REJECT",'
        '"issues":[]}\n```\nvoilà.'
    )
    assert verifier.parse_verdict(raw)["verdict"] == "REJECT"


def test_empty_output_is_fail_safe():
    v = verifier.parse_verdict("")
    assert (
        v["verdict"] == "REVISE"
    )  # Une réponse vide ne doit jamais valoir APPROVED.
    assert v["ok"] is False


def test_invalid_json_is_fail_safe():
    v = verifier.parse_verdict("pas du json du tout")
    assert v["verdict"] == "REVISE"
    assert v["ok"] is False


def test_unknown_verdict_is_fail_safe():
    v = verifier.parse_verdict('{"verdict":"MAYBE","issues":[]}')
    assert v["verdict"] == "REVISE"
    assert v["ok"] is False


def test_approved_with_major_issue_is_downgraded():
    # Un défaut majeur signalé par le modèle invalide son approbation.
    raw = (
        '{"verdict":"APPROVED","issues":[{"severity":"critical",'
        '"claim":"c","problem":"inventé"}]}'
    )
    v = verifier.parse_verdict(raw)
    assert v["verdict"] == "REVISE"


def test_unknown_severity_defaults_to_major():
    raw = (
        '{"verdict":"REVISE","issues":[{"severity":"whatever",'
        '"claim":"c","problem":"p"}]}'
    )
    assert verifier.parse_verdict(raw)["issues"][0]["severity"] == "major"


def test_non_list_issues_ignored():
    v = verifier.parse_verdict('{"verdict":"REVISE","issues":"oops"}')
    assert v["verdict"] == "REVISE"
    assert v["issues"] == []
