"""Reconnaître la voix de l'utilisateur (option) : ignorer la télé, une vidéo, les voisins.

Une empreinte de la voix (un vecteur de 256 nombres) est calculée une fois à partir de
quelques phrases (`voice enroll`), puis chaque phrase entendue est comparée à elle.
Tout se fait sur le PC (sherpa-onnx + modèle WeSpeaker ResNet34, ~26 Mo) ; aucun son ne
quitte la machine et l'empreinte reste dans ~/.cli-anything-rayban.
"""

from __future__ import annotations

import io
import threading
import urllib.request
import wave
from pathlib import Path

BASE = Path.home() / ".cli-anything-rayban"
MODEL = BASE / "models" / "wespeaker_en_voxceleb_resnet34.onnx"
MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/"
             "speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx")
PRINT = BASE / "voiceprint.npy"
DEFAULT_THRESHOLD = 0.45
MIN_SECONDS = 0.8  # en dessous, la phrase est trop courte pour juger : on l'accepte

_lock = threading.Lock()
_extractor = None


class SpeakerError(Exception):
    pass


def available() -> bool:
    try:
        import sherpa_onnx  # noqa: F401
        import numpy  # noqa: F401
        return True
    except ImportError:
        return False


def enrolled() -> bool:
    return PRINT.exists()


def _load():
    global _extractor
    with _lock:
        if _extractor is None:
            if not available():
                raise SpeakerError("sherpa-onnx absent : pip install sherpa-onnx")
            import sherpa_onnx
            if not MODEL.exists():
                MODEL.parent.mkdir(parents=True, exist_ok=True)
                tmp = MODEL.with_suffix(".part")
                urllib.request.urlretrieve(MODEL_URL, tmp)
                tmp.replace(MODEL)
            cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(MODEL), num_threads=2)
            _extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        return _extractor


def _samples(wav_bytes: bytes):
    import numpy as np
    with wave.open(io.BytesIO(wav_bytes)) as w:
        rate, ch = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, rate


def embed(wav_bytes: bytes):
    """Empreinte normalisée d'un enregistrement, ou None s'il est trop court."""
    import numpy as np
    x, rate = _samples(wav_bytes)
    if len(x) < rate * MIN_SECONDS:
        return None
    ex = _load()
    s = ex.create_stream()
    s.accept_waveform(rate, x)
    s.input_finished()
    if not ex.is_ready(s):
        return None
    e = np.array(ex.compute(s), dtype=np.float32)
    n = float(np.linalg.norm(e))
    return e / n if n else None


def enroll(recordings: list[bytes]) -> dict:
    import numpy as np
    embs = [e for e in (embed(r) for r in recordings) if e is not None]
    if len(embs) < 2:
        raise SpeakerError("pas assez de voix entendue : recommence en parlant plus longtemps")
    mean = np.mean(embs, axis=0)
    mean /= np.linalg.norm(mean)
    PRINT.parent.mkdir(parents=True, exist_ok=True)
    np.save(PRINT, mean)
    scores = [float(e @ mean) for e in embs]
    return {"phrases": len(embs), "min_score": round(min(scores), 2), "file": str(PRINT)}


def forget() -> bool:
    if PRINT.exists():
        PRINT.unlink()
        return True
    return False


def score(wav_bytes: bytes) -> float | None:
    """Ressemblance avec la voix enregistrée (−1 à 1), None si impossible à juger."""
    import numpy as np
    if not PRINT.exists():
        return None
    e = embed(wav_bytes)
    if e is None:
        return None
    return float(e @ np.load(PRINT))


def is_user(wav_bytes: bytes, threshold: float = DEFAULT_THRESHOLD) -> tuple[bool, float | None]:
    """(accepté, score). Sans empreinte ou sur une phrase trop courte : accepté."""
    s = score(wav_bytes)
    return (s is None or s >= threshold), s


def warm() -> None:
    if enrolled():
        _load()
