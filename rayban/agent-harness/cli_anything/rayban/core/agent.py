"""Claude « mains libres » avec accès au PC : vue, fichiers, commandes, sessions.

Un seul processus `claude -p` reste ouvert pendant toute la conversation
(entrée et sortie en stream-json). Avantages :
- il garde l'historique lui-même et répond plus vite (pas de démarrage à chaque phrase) ;
- il a un nom fixe (« Lunettes ») : les autres sessions Claude Code peuvent lui écrire,
  et leurs messages déclenchent un tour tout seuls (lus ensuite dans les lunettes).

Sécurité : lire (fichiers, web, photo sur demande, liste des sessions) est libre ;
tout le reste (commande, modification de fichier, message à une session) demande
un « oui » à voix haute. Les demandes de permission arrivent en `control_request`
(`--permission-prompt-tool stdio`) et sont tranchées par `confirm(phrase) -> bool`.
Les réglages, hooks, CLAUDE.md de projet et autres serveurs MCP de l'utilisateur ne
sont pas chargés (`--setting-sources ""` et `--strict-mcp-config`).
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from cli_anything.rayban.core.brain import Brain, BrainError
from cli_anything.rayban.core.intent import CLAUDE, normalize

AGENT_NAME = "Lunettes"
BUILTIN_TOOLS = ["Read", "Glob", "Grep", "WebSearch", "WebFetch", "Bash", "Edit", "Write",
                 "ListAgents", "SendMessage"]
FREE_TOOLS = ["Read", "Glob", "Grep", "WebSearch", "WebFetch", "ListAgents",
              "mcp__rayban__glasses_look", "mcp__rayban__glasses_status",
              "mcp__rayban__pc_find_projects"]
# Le micro et le haut-parleur appartiennent au mode conversation : pas au modèle.
BLOCKED_TOOLS = ["mcp__rayban__glasses_listen", "mcp__rayban__glasses_say",
                 "mcp__rayban__glasses_stream", "mcp__rayban__glasses_snapshot"]

AGENT_PROMPT = (
    "Tu es Claude, dans les lunettes Ray-Ban Meta de l'utilisateur, avec accès à son "
    "ordinateur. Ta réponse est lue à voix haute : une à trois phrases courtes, sans markdown, "
    "sans liste, sans lien, sans émoji, sans chemin de fichier complet sauf si on te le demande. "
    "Le texte reçu vient d'une reconnaissance vocale : devine les mots mal transcrits, et "
    "demande de répéter si la phrase n'a pas de sens.\n"
    "Vue : mcp__rayban__glasses_look prend une photo de ce que l'utilisateur a devant les yeux. "
    "Utilise-le seulement quand sa phrase te demande de regarder, lire, reconnaître ou décrire "
    "quelque chose ; jamais de toi-même.\n"
    "Ordinateur : tu peux lire les fichiers librement. Chaque commande, modification de fichier "
    "ou message à une session est soumis à l'utilisateur, qui confirme à voix haute : fais une "
    "seule action à la fois, la plus simple possible. Ne supprime rien, ne pousse rien, n'envoie "
    "rien vers l'extérieur sans demande explicite.\n"
    "Sessions Claude Code : ListAgents liste les sessions ouvertes sur l'ordinateur, SendMessage "
    "leur écrit (utilise le nom exact). Quand l'utilisateur veut parler à une session, transmets "
    "sa demande FIDÈLEMENT : reprends ses mots, avec chaque nom, nombre, heure, choix et "
    "consigne, sans rien résumer ni ajouter ; si un mot semble mal transcrit, écris ta "
    "correction suivie de ce qu'il a dit entre crochets. Ajoute que la réponse doit être envoyée "
    "par SendMessage à la session « {name} », complète mais sans détails techniques inutiles. "
    "Puis dis à l'utilisateur que tu attends la réponse. Quand tu reçois un message d'une autre "
    "session, rapporte-le fidèlement : « La session X dit : … », avec toutes les questions qu'elle "
    "pose, les choix proposés, les nombres et ce qu'elle attend de lui, en deux à cinq phrases "
    "courtes ; s'il est plus long, donne l'essentiel puis propose le détail.\n"
    "Nouvelle session : quand l'utilisateur demande de créer, lancer ou ouvrir une session, "
    "trouve le dossier avec mcp__rayban__pc_find_projects (s'il y a plusieurs résultats "
    "plausibles, demande lequel), puis ouvre-la avec mcp__rayban__pc_new_session en reprenant "
    "sa demande, complète et claire, comme prompt. allow_edits seulement s'il dit "
    "explicitement qu'elle peut modifier sans demander. Ensuite, annonce le nom de la session.\n"
    "Réponds dans la langue de l'utilisateur (langue réglée : {lang})."
)

YES = {"oui", "ouais", "ok", "okay", "d accord", "vas y", "vas y fais le", "fais le", "go",
       "confirme", "je confirme", "c est bon", "oui vas y", "oui fais le", "oui je confirme",
       "bien sur", "yes", "yep", "yeah", "sure", "do it", "confirm", "oui oui", "affirmatif"}
NO_WORDS = {"non", "nan", "no", "annule", "annuler", "stop", "arrete", "pas", "jamais", "nope"}


def is_yes(text: str) -> bool | None:
    """True = oui, False = non, None = pas compris."""
    norm = normalize(text)
    if not norm:
        return None
    if norm.startswith(("pas de probleme", "pas de souci", "no problem")):
        return True
    words = set(norm.split())
    if words & NO_WORDS:
        return False
    if norm in YES or any(norm.startswith(y + " ") for y in YES if " " not in y and len(y) > 2):
        return True
    return None


def _short(text: str, size: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


def describe(tool: str, data: dict) -> str:
    """Phrase dite dans les lunettes avant d'autoriser un outil."""
    data = data or {}
    if tool == "Bash":
        what = data.get("description") or data.get("command")
        return f"Je vais lancer une commande : {_short(what, 160)}."
    if tool in ("Edit", "Write", "NotebookEdit"):
        path = str(data.get("file_path") or data.get("notebook_path") or "")
        name = re.split(r"[\\/]", path.rstrip("\\/"))[-1] or "un fichier"  # chemin Windows ou POSIX
        verb = "créer ou remplacer" if tool == "Write" else "modifier"
        return f"Je vais {verb} le fichier {name}."
    if tool == "mcp__rayban__pc_new_session":
        folder = re.split(r"[\\/]", str(data.get("folder") or "?").rstrip("\\/"))[-1]
        edits = " Elle pourra modifier les fichiers sans te demander." if data.get("allow_edits") else ""
        return (f"J'ouvre une nouvelle session Claude dans le projet {folder}, avec la demande : "
                f"{_short(data.get('prompt'), 160)}.{edits}")
    if tool == "SendMessage":
        return f"J'envoie à la session {data.get('to') or '?'} : {_short(data.get('message'), 400)}."
    return f"Je vais utiliser l'outil {tool.replace('mcp__rayban__', '').replace('_', ' ')}."


def mcp_config_path() -> Path:
    """Fichier MCP qui donne à l'agent le serveur des lunettes (même Python que la CLI)."""
    from cli_anything.rayban.core.config import config_path
    path = config_path().parent / "voice-mcp.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    cfg = {"mcpServers": {"rayban": {"command": sys.executable,
                                     "args": ["-m", "cli_anything.rayban.mcp_server"]}}}
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return path


class ClaudeAgentBrain(Brain):
    """Claude Code en continu, avec outils et confirmation vocale."""

    name, label = CLAUDE, "Claude"
    wait_phrase = "Je m'en occupe."

    def __init__(self, lang: str, model: str = "sonnet", dirs: list[str] | None = None,
                 timeout: float = 600, command: list[str] | None = None):
        super().__init__(lang)
        self.system = AGENT_PROMPT.format(lang=lang, name=AGENT_NAME)
        self.model, self.timeout = model, timeout
        self.dirs = [d for d in (dirs or [str(Path.home())]) if d and Path(d).is_dir()]
        self.command = command  # pour les tests : remplace `claude`
        self.confirm: Callable[[str], bool] = lambda phrase: False
        self.proc: subprocess.Popen | None = None
        self.events: queue.Queue = queue.Queue()
        self._write = threading.Lock()
        self._busy = threading.Lock()
        self._starting = threading.Lock()

    # -- processus ---------------------------------------------------------------

    def _cmd(self) -> list[str]:
        if self.command:
            return list(self.command)
        exe = shutil.which("claude")
        if not exe:
            raise BrainError("Commande `claude` introuvable (installe Claude Code).",
                             "Claude n'est pas installé sur l'ordinateur.")
        cmd = [exe, "-p", "--model", self.model, "--name", AGENT_NAME,
               "--setting-sources", "", "--strict-mcp-config", "--mcp-config", str(mcp_config_path()),
               "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--system-prompt", self.system,
               "--tools", ",".join(BUILTIN_TOOLS), "--allowedTools", ",".join(FREE_TOOLS),
               "--disallowedTools", ",".join(BLOCKED_TOOLS), "--permission-prompt-tool", "stdio"]
        for d in self.dirs[1:]:
            cmd += ["--add-dir", d]
        return cmd

    def _start(self) -> None:
        with self._starting:  # warm() et ask() peuvent arriver en même temps
            if self.proc and self.proc.poll() is None:
                return
            self._spawn()

    def _spawn(self) -> None:
        self.events = queue.Queue()
        try:
            self.proc = subprocess.Popen(
                self._cmd(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, cwd=self.dirs[0] if self.dirs else None,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"})
        except OSError as e:
            raise BrainError(f"Lancement de Claude impossible : {e}",
                             "Je n'arrive pas à lancer Claude.") from e
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()

    def _read(self, proc: subprocess.Popen) -> None:
        for raw in proc.stdout:
            try:
                ev = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(ev, dict) and ev.get("type") in ("result", "control_request"):
                self.events.put(ev)
        self.events.put({"type": "exit"})

    def _send(self, obj: dict) -> None:
        with self._write:
            try:
                self.proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
                self.proc.stdin.flush()
            except (OSError, ValueError, AttributeError) as e:
                raise BrainError(f"Claude ne répond plus : {e}", "Claude s'est arrêté.") from e

    def _answer_permission(self, ev: dict) -> None:
        req = ev.get("request") or {}
        rid = ev.get("request_id")
        if req.get("subtype") != "can_use_tool":
            self._send({"type": "control_response",
                        "response": {"subtype": "success", "request_id": rid, "response": {}}})
            return
        tool, data = req.get("tool_name", "?"), req.get("input") or {}
        try:
            ok = bool(self.confirm(describe(tool, data)))
        except Exception:  # noqa: BLE001 - dans le doute, refuser
            ok = False
        verdict = ({"behavior": "allow", "updatedInput": data} if ok else
                   {"behavior": "deny", "message": "L'utilisateur a refusé à voix haute. "
                    "Ne réessaie pas sans nouvelle demande de sa part."})
        self._send({"type": "control_response",
                    "response": {"subtype": "success", "request_id": rid, "response": verdict}})

    # -- interface Brain ------------------------------------------------------------

    def warm(self) -> None:
        try:
            self._start()
        except BrainError:
            pass

    def reset(self) -> None:
        self.close()

    def close(self) -> None:
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            try:
                proc.stdin.close()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()

    def _result_text(self, ev: dict) -> str:
        if ev.get("is_error"):
            raise BrainError(f"Claude a échoué : {_short(ev.get('result'), 300)}",
                             "Claude a renvoyé une erreur.")
        return str(ev.get("result") or "").strip()

    def poll(self) -> list[str]:
        """Réponses arrivées sans question (messages d'autres sessions), à lire à voix haute."""
        out: list[str] = []
        if not self.proc or not self._busy.acquire(blocking=False):
            return out
        try:
            while True:
                try:
                    ev = self.events.get_nowait()
                except queue.Empty:
                    break
                if ev["type"] == "control_request":
                    self._answer_permission(ev)
                elif ev["type"] == "result":
                    try:
                        if text := self._result_text(ev):
                            out.append(text)
                    except BrainError as e:
                        out.append(e.spoken)
        finally:
            self._busy.release()
        return out

    def ask(self, question: str) -> str:
        with self._busy:
            self._start()
            late = []
            while True:  # ce qui est arrivé avant la question n'est pas sa réponse
                try:
                    ev = self.events.get_nowait()
                except queue.Empty:
                    break
                if ev["type"] == "result":
                    late.append(ev)
                elif ev["type"] == "control_request":
                    self._answer_permission(ev)
            self._send({"type": "user", "message": {"role": "user", "content": question}})
            deadline = time.monotonic() + self.timeout
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise BrainError("Claude n'a pas fini à temps.", "Claude met trop de temps.")
                try:
                    ev = self.events.get(timeout=left)
                except queue.Empty:
                    continue
                if ev["type"] == "exit":
                    self.proc = None
                    raise BrainError("Le processus Claude s'est arrêté.", "Claude s'est arrêté.")
                if ev["type"] == "control_request":
                    self._answer_permission(ev)
                    continue
                answer = self._result_text(ev)
                if late:  # garder les messages en attente pour poll()
                    for old in late:
                        self.events.put(old)
                return answer


__all__ = ["AGENT_NAME", "ClaudeAgentBrain", "describe", "is_yes", "mcp_config_path"]
