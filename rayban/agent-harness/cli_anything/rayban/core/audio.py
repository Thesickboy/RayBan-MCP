"""Audio des lunettes : écouter (micro + transcription) et parler (synthèse vocale)."""

from __future__ import annotations

import base64

from cli_anything.rayban.core import media
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError

SOURCES = ("auto", "glasses", "bluetooth")  # réponse : "bluetooth" ou "phone"


def listen(client: BridgeClient, seconds: float, lang: str, captures_dir: str,
           source: str = "auto", transcribe: bool = True, save_wav: bool = True,
           out: str | None = None) -> dict:
    if not 1 <= seconds <= 60:
        raise BridgeError("bad_request", "seconds doit être entre 1 et 60")
    if source not in SOURCES:
        raise BridgeError("bad_request", f"source {source!r} invalide ({SOURCES})")
    data = client.listen(seconds, lang, transcribe, source)
    result = {k: v for k, v in data.items() if k != "audio_wav_b64"}
    b64 = data.get("audio_wav_b64")
    if b64:
        wav = base64.b64decode(b64)
        try:
            result["wav"] = media.wav_info(wav)
        except ValueError as e:
            raise BridgeError("bad_audio", str(e)) from e
        if save_wav:
            path = media.save_bytes(media.capture_path(captures_dir, "audio", "wav", out), wav)
            result["path"] = str(path)
    return result


def say(client: BridgeClient, text: str, lang: str, rate: float = 0.5) -> dict:
    text = (text or "").strip()
    if not text:
        raise BridgeError("bad_request", "texte vide")
    if len(text) > 2000:
        raise BridgeError("bad_request", "texte trop long (2000 caractères max)")
    if not 0.0 <= rate <= 1.0:
        raise BridgeError("bad_request", "rate doit être entre 0.0 et 1.0")
    return client.say(text, lang, rate)
