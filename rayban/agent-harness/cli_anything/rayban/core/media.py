"""Vérification et enregistrement des médias reçus du pont (JPEG, WAV)."""

from __future__ import annotations

import io
import struct
import time
import wave
from pathlib import Path

JPEG_MAGIC = b"\xff\xd8\xff"


def jpeg_size(data: bytes) -> tuple[int, int]:
    """Largeur/hauteur lues dans l'en-tête SOF d'un JPEG. Lève ValueError si invalide."""
    if not data.startswith(JPEG_MAGIC):
        raise ValueError("Les données reçues ne sont pas un JPEG (signature FFD8FF absente).")
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB,
                      0xCD, 0xCE, 0xCF):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + seg_len
    raise ValueError("JPEG sans en-tête de dimensions (SOF).")


def wav_info(data: bytes) -> dict:
    """Durée / fréquence / canaux d'un WAV PCM. Lève ValueError si invalide."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("Les données audio reçues ne sont pas un WAV (RIFF/WAVE absent).")
    with wave.open(io.BytesIO(data)) as w:
        frames, rate = w.getnframes(), w.getframerate()
        return {"sample_rate": rate, "channels": w.getnchannels(),
                "sample_width": w.getsampwidth(),
                "duration_s": round(frames / rate, 3) if rate else 0.0}


def capture_path(captures_dir: str, kind: str, ext: str, out: str | None = None) -> Path:
    if out:
        p = Path(out).expanduser()
    else:
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        p = Path(captures_dir).expanduser() / f"{kind}-{stamp}.{ext}"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def save_bytes(path: Path, data: bytes) -> Path:
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return path
