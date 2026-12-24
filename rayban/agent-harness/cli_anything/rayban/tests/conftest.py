"""Les tests n'utilisent jamais la configuration réelle de l'utilisateur
(sinon une voix réglée sur un serveur local ferait parler ce serveur pendant les tests)."""

import pytest


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path, monkeypatch):
    monkeypatch.setenv("RAYBAN_CONFIG", str(tmp_path / "rayban-config.json"))
    monkeypatch.setenv("RAYBAN_VOICE", "iphone")
    monkeypatch.setenv("RAYBAN_STT", "iphone")  # pas de Whisper (lourd) pendant les tests
