"""Voix personnalisée : le PC fabrique le son, l'iPhone le joue dans les lunettes.

Réglage `voice` :
- `iphone` (défaut) : synthèse vocale de l'iPhone (`/v1/say`), comme avant ;
- `server:<url>` : serveur de voix clonée local (`tools/qwen_voice_server.py`, Qwen3-TTS
  accéléré) ; la réponse est découpée en phrases : la première part dans les lunettes
  pendant que la suivante se calcule ;
- `piper:<voix>` : Piper (local, hors ligne, ~30× plus rapide que le temps réel sur un
  processeur ordinaire), par ex. `piper:fr_FR-tom-medium`. Installer avec
  `pip install piper-tts` puis `cli-anything-rayban voice install fr_FR-tom-medium`.

Réglage `voice_effect` : `jarvis` (plus grave, léger reflet métallique et petite pièce,
façon assistant d'IA) ou `none`.

Si la voix du PC échoue (Piper absent, ancienne app sans `/v1/play`…), on retombe
sur la voix de l'iPhone : une alerte ne doit jamais se perdre pour une question de voix.
"""

from __future__ import annotations

import base64
import io
import re
import wave
from pathlib import Path

VOICES_DIR = Path.home() / ".cli-anything-rayban" / "voices"
EFFECTS = ("jarvis", "none")
_cache: dict[str, object] = {}


class VoiceError(RuntimeError):
    pass


def parse(spec: str) -> tuple[str, str]:
    spec = (spec or "iphone").strip()
    engine, _, arg = spec.partition(":")
    engine = engine.lower()
    if engine not in ("iphone", "piper", "server"):
        raise VoiceError(f"voix inconnue : {spec!r} (iphone, piper:<voix> ou server:<url>)")
    if engine == "server" and not arg.startswith(("http://", "https://")):
        raise VoiceError("précise l'adresse du serveur, par ex. server:http://127.0.0.1:8795")
    if engine == "piper" and not arg:
        raise VoiceError("précise la voix Piper, par ex. piper:fr_FR-tom-medium")
    return engine, arg


def piper_model(name: str) -> Path:
    p = Path(name).expanduser()
    if p.suffix == ".onnx" and p.exists():
        return p
    candidate = VOICES_DIR / f"{name}.onnx"
    if candidate.exists():
        return candidate
    raise VoiceError(f"voix Piper {name!r} absente : lance `cli-anything-rayban voice install {name}`")


def _piper():
    """Le paquet s'appelle `piper_tts` depuis la 1.9 (`piper` reste un alias)."""
    try:
        import piper_tts as mod  # type: ignore
    except ImportError:
        try:
            import piper as mod  # type: ignore
        except ImportError as e:
            raise VoiceError("Piper n'est pas installé : pip install piper-tts") from e
    return mod


def _piper_voice(name: str):
    key = f"piper:{name}"
    if key not in _cache:
        _cache[key] = _piper().PiperVoice.load(str(piper_model(name)))
    return _cache[key]


def jarvis_effect(x, sr: int, lower: float = 0.92):
    """Voix plus grave (rééchantillonnage), reflet métallique court et petite pièce."""
    import numpy as np
    n = int(len(x) / lower)
    x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x)
    y = x.copy()
    for ms, gain in ((11, 0.22), (17, 0.12), (45, 0.18), (90, 0.09), (140, 0.05)):
        k = int(sr * ms / 1000)
        y[k:] += gain * x[:-k]
    y -= np.convolve(y, np.ones(64) / 64, mode="same") * 0.5
    peak = float(np.abs(y).max()) or 1.0
    return y / peak * 0.9


def to_wav(samples, sr: int) -> bytes:
    import numpy as np
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm)
    return buf.getvalue()


def speakable(text: str) -> str:
    """Retire ce qui se lit mal (markdown, liens) avant la synthèse."""
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def sentences(text: str, max_len: int = 220) -> list[str]:
    """Découpe en phrases (les très courtes sont regroupées, les très longues coupées aux virgules)."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?…:;])\s+|\n+", speakable_keep_lines(text)) if p.strip()]
    out: list[str] = []
    for p in parts:
        while len(p) > max_len:
            cut = p.rfind(",", 0, max_len)
            cut = cut if cut > 40 else max_len
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
        if len(out) > 1 and len(out[-1]) < 25 and len(out[-1]) + len(p) < max_len:  # la 1re reste courte : elle part plus vite
            out[-1] = f"{out[-1]} {p}"
        elif p:
            out.append(p)
    return out


def speakable_keep_lines(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", " ", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"[ \t]+", " ", text).strip()


def server_tts(url: str, text: str, language: str = "French", timeout: float = 90) -> bytes:
    import requests
    try:
        r = requests.post(url.rstrip("/") + "/tts", json={"text": text, "language": language}, timeout=timeout)
    except requests.RequestException as e:
        raise VoiceError(f"serveur de voix injoignable ({url}) : lance tools/qwen_voice_server.py") from e
    if r.status_code != 200 or not r.content.startswith(b"RIFF"):
        raise VoiceError(f"serveur de voix : erreur {r.status_code}")
    return r.content


LANGS = {"fr": "French", "en": "English", "es": "Spanish", "de": "German", "it": "Italian",
         "pt": "Portuguese", "ja": "Japanese", "ko": "Korean", "zh": "Chinese", "ru": "Russian"}


def language_name(lang: str) -> str:
    return LANGS.get((lang or "fr").split("-")[0].lower(), "French")


# Phrases dites tout le temps : fabriquées une fois, puis rejouées sans attendre. Seulement
# celles-ci : aucune réponse de Claude n'est gardée sur le disque.
FIXED_PHRASES = {
    "Je m'en occupe.", "Je cherche, un instant.", "Tu confirmes ?", "C'est parti.",
    "D'accord, je ne le fais pas.", "Réponds oui ou non.", "Sans réponse claire, je ne le fais pas.",
    "À bientôt.", "Claude t'écoute.", "Je t'écoute de nouveau.",
    "Pour me reparler, ouvre l'application un instant."}


def _phrase_file(text: str, spec: str, lang: str) -> Path | None:
    """Fichier d'une phrase fixe ; None si on ne sait pas quelle voix sert (serveur lancé à la main)."""
    import hashlib
    from cli_anything.rayban.core import config as config_core
    start = config_core.resolve().get("voice_start")
    if not start:
        return None
    stamps = []  # voix réenregistrée sous le même nom : ne pas ressortir l'ancienne
    for quoted, bare in re.findall(r'"([^"]+)"|(\S+)', start):
        name = quoted or bare
        if name.lower().endswith(".wav"):
            try:
                st = Path(name).stat()
                stamps.append(f"{st.st_size}-{st.st_mtime_ns}")
            except OSError:
                pass
    key = hashlib.sha256("\n".join((spec, start, lang, text, *stamps)).encode()).hexdigest()[:20]
    return config_core.config_path().parent / "voice-cache" / f"{key}.wav"


def synthesize(text: str, spec: str, effect: str = "jarvis", rate: float = 0.5, lang: str = "fr-FR") -> bytes:
    """WAV mono 16 bits. `rate` suit l'échelle de /v1/say (0,5 = normal)."""
    engine, arg = parse(spec)
    if engine == "server":
        clean = speakable(text)
        keep = _phrase_file(clean, spec, lang) if clean in FIXED_PHRASES else None
        if keep and keep.exists():
            return keep.read_bytes()
        wav = server_tts(arg, clean, language_name(lang))
        if keep:
            try:
                keep.parent.mkdir(parents=True, exist_ok=True)
                tmp = keep.with_suffix(".part")
                tmp.write_bytes(wav)
                tmp.replace(keep)
            except OSError:
                pass
        return wav
    if engine != "piper":
        raise VoiceError("synthesize ne sert qu'aux voix du PC")
    import numpy as np
    SynthesisConfig = _piper().SynthesisConfig
    voice = _piper_voice(arg)
    speed = max(0.5, min(2.0, 0.5 / max(rate, 0.05)))  # rate 0,5 → 1,0 ; plus haut = plus vite
    lower = 0.92 if effect == "jarvis" else 1.0
    cfg = SynthesisConfig(length_scale=speed * lower)  # dit plus vite, puis rééchantillonné plus grave
    chunks = [c.audio_float_array for c in voice.synthesize(speakable(text), syn_config=cfg)]
    if not chunks:
        raise VoiceError("Piper n'a rien produit")
    x = np.concatenate(chunks).astype(np.float64)
    sr = voice.config.sample_rate
    if effect == "jarvis":
        x = jarvis_effect(x, sr, lower)
    return to_wav(x, sr)


def wav_b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def install(name: str) -> Path:
    """Télécharge une voix Piper dans ~/.cli-anything-rayban/voices."""
    import importlib
    mod = _piper().__name__
    download_voice = importlib.import_module(f"{mod}.download_voices").download_voice
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    download_voice(name, VOICES_DIR)
    return piper_model(name)
