"""Démarre et surveille le serveur de voix clonée (`tools/qwen_voice_server.py`).

Avant, il fallait le lancer à la main : oublié ou arrêté, les lunettes parlaient avec la voix
générique de l'iPhone sans rien dire. Le réglage `voice_start` contient la commande de
lancement ; `talk` l'utilise au début et arrête ce qu'il a lui-même démarré à la fin.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

from cli_anything.rayban.core.voice import VoiceError

LOG = Path.home() / ".cli-anything-rayban" / "voice-server.log"
MIN_GPU_MB = 3000  # modèle 0.6B en fp32 + marge
_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_closing = threading.Event()  # fin de conversation : ne plus rien lancer


def health(url: str, timeout: float = 2) -> str:
    """"ready", "loading", "down", ou "foreign" (un autre programme occupe cette adresse)."""
    try:
        r = requests.get(url.rstrip("/") + "/health", timeout=timeout)
    except requests.ConnectionError:
        return "down"
    except requests.RequestException:
        return "foreign"
    try:
        data = r.json()
    except ValueError:
        return "foreign"
    if r.status_code != 200 or not isinstance(data, dict) or "ready" not in data:
        return "foreign"
    return "ready" if data["ready"] else "loading"


def free_gpu_mb() -> int | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10).stdout
        return max(int(x) for x in out.split())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def last_error() -> str:
    """Dernière ligne utile du journal (l'erreur de Python, le plus souvent)."""
    try:
        lines = [x.strip() for x in LOG.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    except OSError:
        return ""
    return lines[-1][:200] if lines else ""


def _spawn(command: str) -> subprocess.Popen:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"}
    with open(LOG, "w", encoding="utf-8") as log:
        return subprocess.Popen(command if os.name == "nt" else shlex.split(command), stdout=log,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)


def ensure(url: str, command: str = "", wait_s: float = 300, poll_s: float = 1.0) -> str:
    """Rend la voix prête, en lançant le serveur si besoin. VoiceError avec la vraie raison sinon."""
    global _proc
    with _lock:
        _check_closing()
        state = health(url)
        if state == "ready":
            return state
        if state == "foreign":
            raise VoiceError(f"un autre programme utilise déjà {url} : choisis un autre port "
                             "(--port du serveur de voix et config set --voice server:<url>)")
        if state == "down":
            if urlparse(url).hostname not in ("127.0.0.1", "localhost", "::1"):
                raise VoiceError(f"serveur de voix injoignable ({url})")
            if not command:
                raise VoiceError("serveur de voix arrêté, et aucune commande pour le lancer "
                                 "(config set --voice-start \"…\")")
            if _proc is None or _proc.poll() is not None:
                free = free_gpu_mb()
                if free is not None and free < MIN_GPU_MB:
                    raise VoiceError(f"carte graphique presque pleine ({free} Mo libres, il en faut "
                                     f"{MIN_GPU_MB}) : libère-la, par ex. « ollama ps » puis "
                                     "« ollama stop <modèle> »")
                _check_closing()
                try:
                    _proc = _spawn(command)
                except OSError as e:
                    raise VoiceError(f"impossible de lancer le serveur de voix : {e}") from e
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            if _closing.is_set():
                stop()
                _check_closing()
            if health(url) == "ready":
                return "ready"
            if _proc is not None and _proc.poll() is not None:
                raise VoiceError(f"le serveur de voix s'est arrêté : {last_error() or 'voir ' + str(LOG)}")
            time.sleep(poll_s)
        raise VoiceError(f"voix pas prête après {wait_s:.0f} s (journal : {LOG})")


def _check_closing() -> None:
    if _closing.is_set():
        raise VoiceError("arrêt demandé")


def reset() -> None:
    """Début de conversation : autorise de nouveau le lancement."""
    _closing.clear()


def stop() -> None:
    """Arrête le serveur lancé par ce programme (libère la carte graphique), jamais un autre."""
    global _proc
    _closing.set()
    p, _proc = _proc, None
    if p is None or p.poll() is not None:
        return
    if os.name == "nt":  # avec ses enfants (lanceur .bat, venv…) : seulement CE que nous avons lancé
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        p.terminate()
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        p.kill()
