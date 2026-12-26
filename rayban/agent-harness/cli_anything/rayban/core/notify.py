"""Alertes dans les lunettes quand une session Claude Code finit ou attend une réponse.

Branché sur les hooks de Claude Code (`cli-anything-rayban notify install`) :
- UserPromptSubmit : note l'heure de la demande ;
- Stop : « La session X a fini. » si le travail a duré au moins `min_seconds`
  (les réponses courtes ne sont pas annoncées) ;
- Notification : « La session X attend ta réponse. » (autorisation, question).

Si le mode conversation tourne, l'alerte est déposée dans une boîte
(`inbox.jsonl`) qu'il lit entre deux phrases, pour ne pas parler par-dessus.
Sinon elle est dite tout de suite. Un hook ne doit jamais bloquer ni faire
échouer Claude Code : toutes les erreurs sont avalées.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path

from cli_anything.rayban.core import config as config_core

MIN_SECONDS = 60      # durée minimale d'un travail pour annoncer sa fin
DEDUP_SECONDS = 30    # pas deux alertes de suite pour la même session
EVENTS = ("UserPromptSubmit", "Stop", "Notification")


def _base() -> Path:
    return config_core.config_path().parent


def inbox_path() -> Path:
    return _base() / "inbox.jsonl"


def lock_path() -> Path:
    return _base() / "talk.lock"


def state_path() -> Path:
    return _base() / "notify-state.json"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def talk_running() -> bool:
    try:
        return _pid_alive(int(lock_path().read_text(encoding="utf-8").strip()))
    except (OSError, ValueError):
        return False


@contextmanager
def talk_session():
    """Pendant le mode conversation : les alertes passent par la boîte."""
    path = lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(os.getpid()), encoding="utf-8")
    try:
        yield
    finally:
        try:
            if path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                path.unlink()
        except OSError:
            pass


def log_path() -> Path:
    return _base() / "notify.log"


def log(line: str) -> None:
    """Journal des alertes (pour comprendre une alerte pas entendue). Garde ~200 lignes."""
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-199:]
    except OSError:
        lines = []
    lines.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def push(text: str) -> None:
    path = inbox_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.time(), "text": text}, ensure_ascii=False) + "\n")


def take() -> list[str]:
    """Vide la boîte et renvoie les alertes (les plus anciennes d'abord)."""
    path = inbox_path()
    tmp = path.with_suffix(".reading")
    try:
        os.replace(path, tmp)
    except OSError:
        return []
    out = []
    try:
        for line in tmp.read_text(encoding="utf-8").splitlines():
            try:
                text = json.loads(line).get("text")
            except ValueError:
                continue
            if text and (not out or out[-1] != text):
                out.append(text)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return out


def _load_state() -> dict:
    try:
        data = json.loads(state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(state: dict, now: float) -> None:
    cutoff = now - 7 * 86400  # oublier les vieilles sessions
    state = {k: v for k, v in state.items() if isinstance(v, dict) and v.get("t", 0) > cutoff}
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


_TITLE_KEYS = ("agentName", "customTitle", "aiTitle")  # du plus parlant au moins parlant
_TITLE_RE = re.compile(rb'"(agentName|customTitle|aiTitle)"\s*:\s*"((?:[^"\\]|\\.)*)"')
MAX_LABEL_WORDS = 6


def transcript_title(path: str | os.PathLike | None, tail_bytes: int = 4 << 20) -> str | None:
    """Nom de la session tel que Claude Code l'affiche (lu dans son journal JSONL).

    Claude Code réécrit régulièrement ces lignes : on lit d'abord la fin du fichier,
    puis tout le fichier si rien n'y est.
    """
    if not path:
        return None
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            for start in ((max(0, size - tail_bytes), 0) if size > tail_bytes else (0,)):
                f.seek(start)
                found: dict[str, bytes] = {}
                for m in _TITLE_RE.finditer(f.read()):
                    found[m.group(1).decode()] = m.group(2)  # la dernière occurrence gagne
                for key in _TITLE_KEYS:
                    if found.get(key):
                        title = json.loads(b'"' + found[key] + b'"').strip()
                        if title:
                            return title
    except (OSError, ValueError):
        return None
    return None


def _shorten(title: str) -> str:
    words = title.split()
    return " ".join(words[:MAX_LABEL_WORDS]) + ("…" if len(words) > MAX_LABEL_WORDS else "")


def session_label(payload: dict) -> str:
    """« Jarvis assistant vocal… » plutôt que le dossier (souvent le même pour toutes)."""
    title = transcript_title(payload.get("transcript_path"))
    if title:
        return _shorten(title)
    cwd = str(payload.get("cwd") or "").rstrip("\\/")
    return re.split(r"[\\/]", cwd)[-1] or "inconnue"  # chemin Windows ou POSIX


def from_hook(payload: dict, min_seconds: float = MIN_SECONDS, now: float | None = None) -> str | None:
    """Phrase à dire pour un événement de hook, ou None."""
    now = time.time() if now is None else now
    event = payload.get("hook_event_name")
    sid = str(payload.get("session_id") or "?")
    state = _load_state()
    entry = state.get(sid, {})
    text = None
    if event == "UserPromptSubmit":
        entry = {**entry, "start": now}
    elif event == "Stop" and not payload.get("stop_hook_active"):
        start = entry.get("start")
        if start is not None and now - start >= min_seconds:
            text = f"La session {session_label(payload)} a fini."
        entry.pop("start", None)
    elif event == "Notification":
        kind = str(payload.get("notification_type") or "")
        message = str(payload.get("message") or "").lower()
        if kind == "idle_prompt" or "waiting for your input" in message:
            text = None  # simple inactivité : la fin du travail a déjà été annoncée
        else:
            text = f"La session {session_label(payload)} attend ta réponse."
    if text and now - entry.get("said", 0) < DEDUP_SECONDS:
        text = None
    if text:
        entry["said"] = now
    entry["t"] = now
    state[sid] = entry
    _save_state(state, now)
    return text


def deliver(text: str) -> str:
    """Dit l'alerte (ou la confie au mode conversation). Renvoie où elle est partie."""
    if talk_running():
        push(text)
        return "inbox"
    from cli_anything.rayban.core import audio
    from cli_anything.rayban.utils.rayban_backend import BridgeClient
    cfg = config_core.resolve()
    res = audio.say(BridgeClient(cfg["url"], cfg["token"], timeout=8), text, cfg["lang"])
    if isinstance(res, dict) and res.get("voice_fallback"):
        log(f"voix générique de l'iPhone : {res['voice_fallback']}")
    return "glasses"


# -- installation dans ~/.claude/settings.json ----------------------------------------

def settings_path() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "settings.json"


def hook_command() -> str:
    exe = shutil.which("cli-anything-rayban") or str(Path(sys.executable).with_name(
        "cli-anything-rayban.exe" if os.name == "nt" else "cli-anything-rayban"))
    return f'"{exe}" notify hook'


def _ours(group: dict) -> bool:
    return any("cli-anything-rayban" in str(h.get("command", ""))
               and "notify hook" in str(h.get("command", "")) for h in group.get("hooks", []))


def install(path: Path | None = None) -> dict:
    path = path or settings_path()
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    hooks = data.setdefault("hooks", {})
    cmd = hook_command()
    for event in EVENTS:
        groups = [g for g in hooks.get(event, []) if not _ours(g)]
        groups.append({"hooks": [{"type": "command", "command": cmd, "timeout": 15}]})
        hooks[event] = groups
    _write_json(path, data)
    return {"settings": str(path), "events": list(EVENTS), "command": cmd}


def uninstall(path: Path | None = None) -> dict:
    path = path or settings_path()
    if not path.exists():
        return {"settings": str(path), "removed": 0}
    data = json.loads(path.read_text(encoding="utf-8"))
    hooks, removed = data.get("hooks", {}), 0
    for event in list(hooks):
        kept = [g for g in hooks[event] if not _ours(g)]
        removed += len(hooks[event]) - len(kept)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if not hooks:
        data.pop("hooks", None)
    _write_json(path, data)
    return {"settings": str(path), "removed": removed}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".rayban.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


__all__ = ["deliver", "from_hook", "install", "log", "push", "take", "talk_running",
           "talk_session", "uninstall"]
