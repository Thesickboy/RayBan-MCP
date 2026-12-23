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


def listen_phrase(client: BridgeClient, lang: str, max_seconds: float = 30,
                  silence_s: float = 1.2, wait_s: float = 8, source: str = "auto",
                  hints: list[str] | None = None) -> dict:
    """Écoute une phrase : s'arrête quand l'utilisateur se tait. Aucun son n'est gardé."""
    if not 1 <= max_seconds <= 60:
        raise BridgeError("bad_request", "la durée maximale doit être entre 1 et 60")
    if not 0.3 <= silence_s <= 5:
        raise BridgeError("bad_request", "le silence de fin doit être entre 0.3 et 5")
    if not 1 <= wait_s <= 30:
        raise BridgeError("bad_request", "l'attente doit être entre 1 et 30")
    if source not in SOURCES:
        raise BridgeError("bad_request", f"source {source!r} invalide ({SOURCES})")
    data = client.listen_phrase(max_seconds, silence_s, wait_s, lang, source, hints or [])
    data.pop("audio_wav_b64", None)
    return data


def say(client: BridgeClient, text: str, lang: str, rate: float = 0.5) -> dict:
    text = (text or "").strip()
    if not text:
        raise BridgeError("bad_request", "texte vide")
    if len(text) > 2000:
        raise BridgeError("bad_request", "texte trop long (2000 caractères max)")
    if not 0.0 <= rate <= 1.0:
        raise BridgeError("bad_request", "rate doit être entre 0.0 et 1.0")
    return speak(client, text, lang, rate)


def speak(client: BridgeClient, text: str, lang: str, rate: float = 0.5,
          voice: str | None = None, effect: str | None = None) -> dict:
    """Voix réglée (`voice`) : PC (Piper + /v1/play) ou iPhone ; repli sur l'iPhone."""
    from cli_anything.rayban.core import config as config_core
    from cli_anything.rayban.core import voice as voice_core
    if voice is None or effect is None:
        cfg = config_core.resolve()
        voice = voice if voice is not None else cfg.get("voice", "iphone")
        effect = effect if effect is not None else cfg.get("voice_effect", "jarvis")
    try:
        engine, _ = voice_core.parse(voice)
    except voice_core.VoiceError:
        engine = "iphone"
    if engine == "iphone":
        return client.say(text, lang, rate)
    try:
        wav = voice_core.synthesize(text, voice, effect, rate)
        res = client.post_json("/v1/play", {"audio_b64": voice_core.wav_b64(wav)}, timeout=120)
        res.setdefault("spoken", res.get("played", True))
        res["voice"] = voice
        return res
    except voice_core.VoiceError as e:
        fallback = f"voix du PC indisponible ({e})"
    except BridgeError as e:
        if e.code not in ("not_found", "bad_request"):
            raise  # app injoignable, arrière-plan… : l'iPhone n'y arriverait pas mieux
        fallback = "app iPhone trop ancienne pour la voix du PC (mets-la à jour)"
    res = client.say(text, lang, rate)
    res["voice"] = "iphone"
    res["voice_fallback"] = fallback
    return res
