"""Voix personnalisée : le PC fabrique le son, l'iPhone le joue dans les lunettes.

Réglage `voice` :
- `iphone` (défaut) : synthèse vocale de l'iPhone (`/v1/say`), comme avant ;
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
    if engine not in ("iphone", "piper"):
        raise VoiceError(f"voix inconnue : {spec!r} (iphone ou piper:<voix>)")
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


def synthesize(text: str, spec: str, effect: str = "jarvis", rate: float = 0.5) -> bytes:
    """WAV mono 16 bits. `rate` suit l'échelle de /v1/say (0,5 = normal)."""
    engine, arg = parse(spec)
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
