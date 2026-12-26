"""Ouvrir une nouvelle session Claude Code, dans une fenêtre visible, depuis la voix.

« Crée une session dans le projet Jarvis pour corriger le bouton » :
1. `find_projects("jarvis")` cherche le dossier parmi les dossiers autorisés
   (`claude_dirs`) et leurs sous-dossiers (2 niveaux) ;
2. `create_session(dossier, demande)` ouvre une fenêtre de terminal qui lance
   `claude --name <nom> "<demande>"` dans ce dossier.

La session est une session Claude Code normale : on la retrouve à l'écran, elle apparaît
dans ListAgents (on peut lui écrire avec SendMessage) et les alertes des lunettes la
nomment. Ses permissions restent celles de l'utilisateur : si elle demande une
autorisation, l'alerte « la session X attend ta réponse » le signale.
"""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

SKIP_DIRS = {"node_modules", "__pycache__", "venv", "site-packages", "AppData", "Library",
             "Windows", "Program Files", "Program Files (x86)", "ProgramData", "$Recycle.Bin",
             "System Volume Information", "dist", "build", "target"}
MAX_DEPTH = 2
REPORT_TO = "Lunettes"


class SessionError(RuntimeError):
    pass


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


@dataclass
class Project:
    path: Path
    score: float


def _walk(root: Path, depth: int = 0):
    try:
        entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
    except OSError:
        return
    for e in entries:
        try:
            if not e.is_dir(follow_symlinks=False):
                continue
        except OSError:
            continue
        if e.name.startswith((".", "$")) or e.name in SKIP_DIRS or e.name.startswith(".venv"):
            continue
        yield Path(e.path)
        if depth + 1 < MAX_DEPTH:
            yield from _walk(Path(e.path), depth + 1)


def find_projects(query: str, roots: list[str | Path], limit: int = 5) -> list[Project]:
    """Dossiers dont le nom ressemble à `query` (« jarvis », « le projet pokz »…)."""
    q = _norm(query)
    for filler in ("le projet ", "projet ", "le dossier ", "dossier ", "la ", "le ", "les "):
        if q.startswith(filler):
            q = q[len(filler):]
    if not q:
        return []
    q_compact = q.replace(" ", "")
    found: dict[Path, float] = {}
    for root in roots:
        root = Path(root)
        if not root.is_dir():
            continue
        for d in _walk(root):
            name = _norm(d.name)
            compact = name.replace(" ", "")
            if not compact:
                continue
            if compact == q_compact:
                score = 3.0
            elif compact.startswith(q_compact) or q_compact.startswith(compact) and len(compact) >= 4:
                score = 2.0
            elif q_compact in compact or all(w in name.split() for w in q.split()):
                score = 1.0
            else:
                continue
            score -= 0.1 * (len(d.parts) - len(root.parts))  # le moins profond d'abord
            found[d] = max(found.get(d, -9), score)
    ranked = sorted(found.items(), key=lambda kv: (-kv[1], len(str(kv[0]))))
    return [Project(p, s) for p, s in ranked[:limit]]


def resolve_folder(folder: str, roots: list[str | Path]) -> Path:
    """Chemin existant tel quel, sinon le projet qui ressemble le plus au nom donné."""
    p = Path(os.path.expandvars(os.path.expanduser(folder.strip().strip('"'))))
    if p.is_absolute() and p.is_dir():
        return p
    matches = find_projects(folder, roots)
    if not matches:
        raise SessionError(f"Aucun dossier ne ressemble à « {folder} » dans les dossiers autorisés.")
    best = matches[0]
    if len(matches) > 1 and matches[1].score == best.score:
        names = ", ".join(str(m.path) for m in matches[:3])
        raise SessionError(f"Plusieurs dossiers possibles pour « {folder} » : {names}. Précise lequel.")
    return best.path


def claude_state_path() -> Path:
    return Path(os.environ.get("RAYBAN_CLAUDE_STATE") or Path.home() / ".claude.json")


def is_trusted(folder: Path, state: Path | None = None) -> bool | None:
    """Le dossier a-t-il déjà reçu « Trust this folder » dans Claude Code ? (lecture seule)

    None = on ne sait pas (fichier absent ou illisible). On ne coche jamais nous-mêmes :
    cette question est une protection de Claude Code, l'utilisateur y répond lui-même.
    """
    import json
    state = state or claude_state_path()
    try:
        projects = json.loads(state.read_text(encoding="utf-8")).get("projects", {})
    except (OSError, ValueError):
        return None
    wanted = {str(folder).replace("\\", "/").rstrip("/").lower(),
              str(folder.resolve()).replace("\\", "/").rstrip("/").lower()}
    return any(k.replace("\\", "/").rstrip("/").lower() in wanted and v.get("hasTrustDialogAccepted")
               for k, v in projects.items() if isinstance(v, dict))


def session_name(folder: Path, given: str | None = None) -> str:
    name = (given or "").strip() or f"{folder.name} {time.strftime('%Hh%M')}"
    return re.sub(r"[\r\n\"]+", " ", name)[:60]


def _ps_text(text: str) -> str:
    """Texte quelconque dans un script PowerShell, sans guillemets à protéger.

    PowerShell prend aussi ’ ‘ ‚ ‛ pour des apostrophes : un texte entre apostrophes pouvait se
    refermer tout seul et la suite devenir une commande. En base64, rien n'est interprété.
    """
    b64 = base64.b64encode(text.encode("utf-8")).decode()
    return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{b64}')))"


def _native_arg(text: str) -> str:
    """PowerShell 5.1 ne protège pas les guillemets des arguments d'un .exe : on le fait."""
    text = re.sub(r'(\\*)"', r'\1\1\\"', text)
    return re.sub(r"(\\+)$", r"\1\1", text)


def launch_command(folder: Path, prompt: str, name: str, claude: str,
                   permission_mode: str | None = None) -> list[str]:
    """Commande qui ouvre la fenêtre (Windows : PowerShell encodé, pas de souci de guillemets)."""
    args = [claude, "--name", name]
    if permission_mode:
        args += ["--permission-mode", permission_mode]
    if prompt:
        # Une espace devant : jamais une option, et PowerShell 5.1 garde bien un seul argument.
        args.append(" " + prompt if prompt.startswith("-") or '"' in prompt else prompt)
    if sys.platform == "win32":
        script = (f"$Host.UI.RawUI.WindowTitle = {_ps_text('Claude - ' + name)}; "
                  f"Set-Location -LiteralPath {_ps_text(str(folder))}; "
                  "& " + " ".join([_ps_text(args[0]), *(_ps_text(_native_arg(a)) for a in args[1:])]))
        encoded = base64.b64encode(script.encode("utf-16-le")).decode()
        return ["powershell.exe", "-NoLogo", "-NoExit", "-EncodedCommand", encoded]
    import shlex
    line = f"cd {shlex.quote(str(folder))} && " + " ".join(shlex.quote(a) for a in args)
    if sys.platform == "darwin":
        osa = line.replace("\\", "\\\\").replace('"', '\\"')
        return ["osascript", "-e", f'tell application "Terminal" to do script "{osa}"',
                "-e", 'tell application "Terminal" to activate']
    term = shutil.which("x-terminal-emulator") or shutil.which("gnome-terminal") or shutil.which("xterm")
    if not term:
        raise SessionError("Aucun terminal graphique trouvé pour ouvrir la session.")
    if term.endswith("gnome-terminal"):
        return [term, "--", "bash", "-lc", line + "; exec bash"]
    return [term, "-e", "bash", "-lc", line + "; exec bash"]


def create_session(folder: str, prompt: str, roots: list[str | Path], name: str | None = None,
                   report_back: bool = False, allow_edits: bool = False) -> dict:
    """Ouvre la fenêtre et renvoie {name, folder, pid}."""
    claude = shutil.which("claude")
    if not claude:
        raise SessionError("Claude Code (commande `claude`) est introuvable sur cet ordinateur.")
    if sys.platform == "win32" and claude.lower().endswith((".cmd", ".bat")):
        # cmd.exe relirait la demande comme une commande (« & », %PATH%…).
        raise SessionError("Cette installation de Claude Code (npm) ne permet pas d'ouvrir une session à la "
                           "voix sans risque : installe la version Windows de Claude Code (claude.exe).")
    path = resolve_folder(folder, roots)
    allowed = [Path(r).resolve() for r in roots if Path(r).exists()]
    if allowed and not any(path.resolve() == r or r in path.resolve().parents for r in allowed):
        raise SessionError(f"{path} est hors des dossiers autorisés.")
    if is_trusted(path) is False:
        raise SessionError(
            f"Claude Code n'a encore jamais été ouvert dans {path.name} : il demanderait « Trust this "
            "folder ? » et la fenêtre resterait bloquée. Ouvre Claude Code une fois dans ce dossier "
            "sur l'ordinateur, réponds oui, puis redemande.")
    label = session_name(path, name)
    text = prompt.strip()
    if report_back and text:
        text += (f"\n\nQuand tu as fini (ou si tu es bloqué), envoie un résumé d'une ou deux phrases "
                 f"par SendMessage à la session « {REPORT_TO} ».")
    cmd = launch_command(path, text, label, claude, "acceptEdits" if allow_edits else None)
    if sys.platform == "win32":
        # Nouvelle console à elle : surtout ne pas rediriger ses entrées/sorties, sinon
        # PowerShell lit une fin de fichier et la fenêtre se referme aussitôt.
        proc = subprocess.Popen(cmd, cwd=str(path), creationflags=subprocess.CREATE_NEW_CONSOLE)
    else:
        proc = subprocess.Popen(cmd, cwd=str(path), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
    return {"name": label, "folder": str(path), "pid": proc.pid, "allow_edits": allow_edits}
