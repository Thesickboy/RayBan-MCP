"""Configuration persistante : adresse du pont, jeton, dossier des captures.

Ordre de priorité : options de ligne de commande > variables d'environnement
(RAYBAN_BRIDGE_URL, RAYBAN_BRIDGE_TOKEN, RAYBAN_CAPTURES_DIR, RAYBAN_CONFIG)
> fichier ~/.cli-anything-rayban/config.json.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULTS = {
    "url": "",
    "token": "",
    "captures_dir": str(Path.home() / ".cli-anything-rayban" / "captures"),
    "lang": "fr-FR",
    "brain": "claude",
    "claude_model": "sonnet",
    "ollama_model": "",  # vide = premier modèle installé
    "ollama_url": "http://127.0.0.1:11434",
    # web : recherche web seulement. pc : vue + fichiers + commandes (confirmées à la voix)
    # + sessions Claude Code.
    "claude_access": "web",
    "claude_dirs": "",  # dossiers lisibles en mode pc, séparés par « ; » (vide = dossier perso)
    "notify_min_seconds": "60",  # durée minimale d'un travail pour annoncer sa fin
    "voice": "iphone",  # iphone, ou piper:<voix> (voix fabriquée sur le PC)
    "voice_start": "",  # commande qui lance le serveur de voix (voice = server:…) avec talk
    "voice_effect": "jarvis",  # jarvis ou none (voix du PC seulement)
    "stt": "",  # transcription : whisper[:modèle] (défaut si installé) ou iphone
    "sleep_mic": "app",  # micro : app (choix fait dans l'app), glasses, ou phone (belle musique)
    "voice_check": "off",  # on : ignorer les phrases qui ne sont pas de la voix enregistrée
    "voice_threshold": "0.45",  # ressemblance minimale (0 à 1) avec la voix enregistrée
}
KEYS = tuple(DEFAULTS)
ACCESS = ("web", "pc")
ENV = {"url": "RAYBAN_BRIDGE_URL", "token": "RAYBAN_BRIDGE_TOKEN",
       "captures_dir": "RAYBAN_CAPTURES_DIR", "lang": "RAYBAN_LANG",
       "brain": "RAYBAN_BRAIN", "claude_model": "RAYBAN_CLAUDE_MODEL",
       "ollama_model": "RAYBAN_OLLAMA_MODEL", "ollama_url": "RAYBAN_OLLAMA_URL",
       "claude_access": "RAYBAN_CLAUDE_ACCESS", "claude_dirs": "RAYBAN_CLAUDE_DIRS",
       "notify_min_seconds": "RAYBAN_NOTIFY_MIN_SECONDS",
       "voice": "RAYBAN_VOICE", "voice_start": "RAYBAN_VOICE_START", "voice_effect": "RAYBAN_VOICE_EFFECT",
       "sleep_mic": "RAYBAN_SLEEP_MIC", "stt": "RAYBAN_STT",
       "voice_check": "RAYBAN_VOICE_CHECK", "voice_threshold": "RAYBAN_VOICE_THRESHOLD"}


def dirs(cfg: dict) -> list[str]:
    return [d.strip() for d in str(cfg.get("claude_dirs") or "").split(";") if d.strip()] \
        or [str(Path.home())]


def config_path() -> Path:
    env = os.environ.get("RAYBAN_CONFIG")
    return Path(env) if env else Path.home() / ".cli-anything-rayban" / "config.json"


def load_file() -> dict:
    p = config_path()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RuntimeError(f"Fichier de configuration illisible : {p} ({e})") from e
    return {k: v for k, v in data.items() if k in KEYS}


def save(updates: dict) -> dict:
    bad = set(updates) - set(KEYS)
    if bad:
        raise ValueError(f"Clés inconnues : {sorted(bad)} (connues : {list(KEYS)})")
    data = load_file()
    data.update({k: v for k, v in updates.items() if v is not None})
    p = config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
    return data


def resolve(overrides: dict | None = None) -> dict:
    """Configuration effective, avec l'origine de chaque valeur."""
    file_cfg = load_file()
    out, source = {}, {}
    for k in KEYS:
        val, src = DEFAULTS[k], "défaut"
        if file_cfg.get(k):
            val, src = file_cfg[k], "fichier"
        if os.environ.get(ENV[k]):
            val, src = os.environ[ENV[k]], "env"
        if overrides and overrides.get(k):
            val, src = overrides[k], "option"
        out[k], source[k] = val, src
    out["_source"] = source
    return out


def masked(cfg: dict) -> dict:
    view = {k: cfg[k] for k in KEYS}
    tok = view.get("token") or ""
    view["token"] = (tok[:3] + "…" + tok[-2:]) if len(tok) > 6 else ("***" if tok else "")
    view["config_file"] = str(config_path())
    view["source"] = cfg.get("_source", {})
    return view
