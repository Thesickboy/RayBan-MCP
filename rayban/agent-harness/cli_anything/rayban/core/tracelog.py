"""Journal des conversations (`talk.log`) : durées, scores de voix et pannes, JAMAIS les paroles."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

MAX_BYTES = 500_000
_lock = threading.Lock()


def path() -> Path:
    from cli_anything.rayban.core.config import config_path
    return config_path().parent / "talk.log"


def trace(kind: str, **data) -> None:
    line = " ".join([time.strftime("%Y-%m-%d %H:%M:%S"), kind,
                     *(f"{k}={v}" for k, v in data.items() if v is not None)])
    try:
        with _lock:
            p = path()
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists() and p.stat().st_size > MAX_BYTES:
                os.replace(p, p.with_suffix(".old.log"))
            with p.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
    except OSError:  # un journal ne doit jamais gêner la conversation
        pass
