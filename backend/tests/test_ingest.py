"""Inscription d’une base par le lanceur local, sans connexion réseau."""

from unittest import mock

import pytest

import ingest


def test_registration_refuses_duplicate_without_sending_a_write() -> None:
    call = mock.Mock(
        return_value={"affaires": [{"id": "test", "name": "Équipements"}]}
    )
    with pytest.raises(ingest.DuplicateBaseError, match="test"):
        ingest.register("ÉQUIPEMENTS", "archives", call)
    call.assert_called_once_with("/affaires", None)


def test_registration_keeps_relative_path_and_returns_server_result() -> None:
    created = {"id": "base", "name": "Équipements"}
    call = mock.Mock(side_effect=[{"affaires": []}, created])
    assert ingest.register("Équipements", "services/salles", call) == created
    assert call.call_args_list == [
        mock.call("/affaires", None),
        mock.call(
            "/affaires", {"name": "Équipements", "path": "services/salles"}
        ),
    ]
