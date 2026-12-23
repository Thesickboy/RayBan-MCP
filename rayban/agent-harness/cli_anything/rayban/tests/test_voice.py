"""Voix personnalisée : choix du moteur et repli sur la voix de l'iPhone."""

import base64

import pytest

from cli_anything.rayban.core import audio, voice
from cli_anything.rayban.utils.rayban_backend import BridgeError


class FakeClient:
    def __init__(self, play_error=None):
        self.play_error = play_error
        self.calls = []

    def say(self, text, lang, rate):
        self.calls.append(("say", text))
        return {"spoken": True, "duration_s": 1.0, "audio_route": "glasses"}

    def post_json(self, path, body=None, timeout=None):
        self.calls.append((path, len(body["audio_b64"])))
        if self.play_error:
            raise self.play_error
        return {"played": True, "duration_s": 1.0, "audio_route": "glasses"}


def test_parse():
    assert voice.parse("iphone") == ("iphone", "")
    assert voice.parse("piper:fr_FR-tom-medium") == ("piper", "fr_FR-tom-medium")
    for bad in ("piper", "eleven:x"):
        with pytest.raises(voice.VoiceError):
            voice.parse(bad)


def test_speakable():
    assert voice.speakable("**Fini** : voir https://x.y/z `code`") == "Fini : voir code"


def test_iphone_voice_unchanged():
    c = FakeClient()
    assert audio.speak(c, "salut", "fr-FR", 0.5, "iphone", "jarvis")["spoken"]
    assert c.calls == [("say", "salut")]


def test_pc_voice_plays_wav(monkeypatch):
    monkeypatch.setattr(voice, "synthesize", lambda *a, **k: b"RIFF....WAVE")
    c = FakeClient()
    res = audio.speak(c, "salut", "fr-FR", 0.5, "piper:x", "jarvis")
    assert res["voice"] == "piper:x" and c.calls[0][0] == "/v1/play"


def test_fallbacks(monkeypatch):
    def broken(*a, **k):
        raise voice.VoiceError("Piper absent")
    monkeypatch.setattr(voice, "synthesize", broken)
    res = audio.speak(FakeClient(), "salut", "fr-FR", 0.5, "piper:x", "none")
    assert res["voice"] == "iphone" and "Piper absent" in res["voice_fallback"]

    monkeypatch.setattr(voice, "synthesize", lambda *a, **k: b"RIFF")
    old_app = FakeClient(BridgeError("not_found", "/v1/play", 404))
    res = audio.speak(old_app, "salut", "fr-FR", 0.5, "piper:x", "none")
    assert res["voice"] == "iphone" and "ancienne" in res["voice_fallback"]

    with pytest.raises(BridgeError):  # app injoignable : pas de repli inutile
        audio.speak(FakeClient(BridgeError("unreachable", "x")), "salut", "fr-FR", 0.5, "piper:x", "none")


def test_wav_and_effect():
    np = pytest.importorskip("numpy")
    x = np.sin(np.linspace(0, 400, 16000))
    y = voice.jarvis_effect(x, 16000)
    assert len(y) > len(x) and float(np.abs(y).max()) <= 0.9001
    data = voice.to_wav(y, 16000)
    assert data[:4] == b"RIFF" and base64.b64decode(voice.wav_b64(data)) == data
