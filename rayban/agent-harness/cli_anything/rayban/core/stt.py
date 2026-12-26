"""Transcription sur le PC avec Whisper (faster-whisper), plus fiable en français que
la reconnaissance de l'iPhone pour les noms, les nombres et les phrases longues.

Réglage `stt` : `whisper` (défaut si faster-whisper est installé), `whisper:<modèle>`
(ex. `whisper:large-v3-turbo`, `whisper:medium`) ou `iphone` (texte de l'iPhone tel quel).
Installation : `pip install faster-whisper`. Carte NVIDIA utilisée si elle est là, sinon le
processeur. Si Whisper échoue, on garde le texte de l'iPhone : une phrase n'est jamais perdue.
"""

from __future__ import annotations

import io
import os
import re
import sys
import threading
import wave
from pathlib import Path

DEFAULT_MODEL = "large-v3-turbo"
_model = None
_model_name = None
_lock = threading.Lock()

# Le contexte aide Whisper à écrire les noms propres comme il faut. Jamais en veille : il lui
# souffle « Claude » (sur du bruit, ou « le cloud est en panne » → « Claude est en panne »).
PROMPT = ("Conversation en français avec Claude, l'assistant, dans des lunettes Ray-Ban Meta. "
          "Noms possibles : Claude, Ollama, session, Claude Code, Ray-Ban.")


class STTError(RuntimeError):
    pass


def available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def parse(spec: str | None) -> tuple[str, str]:
    spec = (spec or "").strip() or ("whisper" if available() else "iphone")
    engine, _, arg = spec.partition(":")
    engine = engine.lower()
    if engine not in ("whisper", "iphone"):
        raise STTError(f"transcription inconnue : {spec!r} (whisper, whisper:<modèle> ou iphone)")
    return engine, arg or DEFAULT_MODEL


def _cuda_dlls() -> None:
    """Windows : les bibliothèques CUDA des paquets nvidia-* ne sont pas sur le PATH."""
    if sys.platform != "win32":
        return
    for site in map(Path, sys.path):
        nv = site / "nvidia"
        if nv.is_dir():
            for bin_dir in nv.glob("*/bin"):
                try:
                    os.add_dll_directory(str(bin_dir))
                except OSError:
                    pass
                os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"


def _load(name: str):
    global _model, _model_name
    if _model is not None and _model_name == name:
        return _model
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise STTError("faster-whisper n'est pas installé : pip install faster-whisper") from e
    _cuda_dlls()
    last = None
    # int8 sur carte NVIDIA (même ancienne), sinon processeur.
    for device, compute in (("cuda", "int8_float32"), ("cuda", "float32"), ("cpu", "int8")):
        try:
            _model = WhisperModel(name, device=device, compute_type=compute)
            _model_name = name
            return _model
        except Exception as e:  # pas de carte, pilote, bibliothèque manquante…
            last = e
    raise STTError(f"Whisper n'a pas pu démarrer : {last}")


def _samples(wav_bytes: bytes):
    import numpy as np
    with wave.open(io.BytesIO(wav_bytes)) as w:
        if w.getsampwidth() != 2:
            raise STTError("WAV 16 bits attendu")
        rate, channels = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if channels > 1:
        x = x.reshape(-1, channels).mean(axis=1)
    if rate != 16000:  # Whisper veut du 16 kHz
        n = int(len(x) * 16000 / rate)
        x = np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
    return x


def speech_seconds(wav_bytes: bytes) -> float | None:
    """Durée de vraie parole (détecteur Silero, ~10 ms de calcul). None si impossible à dire."""
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        parts = get_speech_timestamps(_samples(wav_bytes), VadOptions(
            min_speech_duration_ms=100, min_silence_duration_ms=300, speech_pad_ms=100))
        return sum(p["end"] - p["start"] for p in parts) / 16000
    except Exception:  # noqa: BLE001 - absent ou son illisible : les autres filtres décident
        return None


def is_echo(text: str) -> bool:
    """Whisper qui recopie sa phrase d'aide au lieu d'écouter."""
    words = re.findall(r"\w+", text.lower())
    helper = " ".join(re.findall(r"\w+", PROMPT.lower())) + " claude ollama"
    return len(words) >= 4 and " ".join(words) in helper


def transcribe(wav_bytes: bytes, lang: str = "fr-FR", model: str = DEFAULT_MODEL,
               hints: list[str] | None = None) -> str:
    x = _samples(wav_bytes)
    if len(x) < 16000 * 0.3:
        return ""
    prompt = f"{PROMPT} {', '.join(hints)}." if hints else None
    with _lock:
        m = _load(model)
        segments, _info = m.transcribe(x, language=(lang or "fr").split("-")[0], beam_size=5,
                                       vad_filter=True, initial_prompt=prompt,
                                       condition_on_previous_text=False)
        text = " ".join(s.text.strip() for s in segments)
    text = " ".join(text.split())
    return "" if is_echo(text) else text


def warm(model: str = DEFAULT_MODEL) -> None:
    """Charge le modèle à l'avance (la première phrase n'attend pas)."""
    with _lock:
        _load(model)
