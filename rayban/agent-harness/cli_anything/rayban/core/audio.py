"""Audio des lunettes : écouter (micro + transcription) et parler (synthèse vocale)."""

from __future__ import annotations

import base64

from cli_anything.rayban.core import media
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError

SOURCES = ("auto", "glasses", "bluetooth", "phone")  # réponse : "bluetooth" ou "phone"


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
                  hints: list[str] | None = None, cue: bool = True, keep_audio: bool = False) -> dict:
    """Écoute une phrase : s'arrête quand l'utilisateur se tait. Aucun son n'est gardé."""
    if not 1 <= max_seconds <= 60:
        raise BridgeError("bad_request", "la durée maximale doit être entre 1 et 60")
    if not 0.3 <= silence_s <= 5:
        raise BridgeError("bad_request", "le silence de fin doit être entre 0.3 et 5")
    if not 1 <= wait_s <= 30:
        raise BridgeError("bad_request", "l'attente doit être entre 1 et 30")
    if source not in SOURCES:
        raise BridgeError("bad_request", f"source {source!r} invalide ({SOURCES})")
    data = client.listen_phrase(max_seconds, silence_s, wait_s, lang, source, hints or [], cue,
                                include_audio=keep_audio)
    if not keep_audio:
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


def _speak_pipelined(client: BridgeClient, text: str, voice: str, lang: str) -> dict:
    """Phrase par phrase : la phrase N joue dans les lunettes pendant que N+1 se calcule."""
    from concurrent.futures import ThreadPoolExecutor
    from cli_anything.rayban.core import voice as voice_core
    parts = voice_core.sentences(text) or [text]
    total, res = 0.0, {}
    with ThreadPoolExecutor(max_workers=1) as pool:
        nxt = pool.submit(voice_core.synthesize, parts[0], voice, "none", 0.5, lang)
        for i in range(len(parts)):
            wav = nxt.result()  # une erreur de voix sur la 1re phrase → repli iPhone
            if i + 1 < len(parts):
                nxt = pool.submit(voice_core.synthesize, parts[i + 1], voice, "none", 0.5, lang)
            res = client.post_json("/play", {"audio_b64": voice_core.wav_b64(wav)}, timeout=120)
            total += float(res.get("duration_s") or 0)
    res["duration_s"] = round(total, 2)
    res["sentences"] = len(parts)
    return res


def render(text: str, lang: str) -> bytes | None:
    """Fabrique une phrase à l'avance sur le PC ; None si c'est à l'iPhone de parler."""
    from cli_anything.rayban.core import config as config_core
    from cli_anything.rayban.core import voice as voice_core
    cfg = config_core.resolve()
    spec = cfg.get("voice", "iphone")
    if voice_core.parse(spec)[0] == "iphone" or len(voice_core.sentences(text)) != 1:
        return None
    return voice_core.synthesize(text, spec, cfg.get("voice_effect", "jarvis"), 0.5, lang)


def play_wav(client: BridgeClient, wav: bytes) -> dict:
    return client.post_json("/play", {"audio_b64": base64.b64encode(wav).decode()}, timeout=120)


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
        if engine == "server":
            res = _speak_pipelined(client, text, voice, lang)
        else:
            wav = voice_core.synthesize(text, voice, effect, rate)
            res = client.post_json("/play", {"audio_b64": voice_core.wav_b64(wav)}, timeout=120)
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
