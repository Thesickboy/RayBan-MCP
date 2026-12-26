"""Garde-fous de l'accès au PC : quoi interdire, quoi annoncer, comment comprendre « oui ».

Trois niveaux pour une action demandée par Claude :
- interdite à la voix (`forbidden`) : dossiers de secrets, commandes irréversibles ;
- permise après un « oui » clair, en annonçant la VRAIE action (`describe`) ;
- libre : lire dans les dossiers autorisés, chercher sur le web, regarder sur demande.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from cli_anything.rayban.core.intent import normalize

# -- secrets --------------------------------------------------------------------

SECRET_DIRS = (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".claude",
               ".cli-anything-rayban", "AppData", "gcloud")
SECRET_FILES = (".env", ".env.*", ".claude.json", ".git-credentials", ".netrc", "_netrc", ".npmrc",
                ".pypirc", "*.pem", "*.key", "*.pfx", "*.p12", "*.kdbx", "id_rsa*", "id_ed25519*",
                "id_ecdsa*", "credentials.json", "secrets.json")


def permission_settings() -> dict:
    """Réglages Claude Code : « ask » passe avant toute autorisation automatique, « deny » avant tout."""
    paths = [f"//**/{d}/**" for d in SECRET_DIRS] + [f"//**/{f}" for f in SECRET_FILES]
    return {"permissions": {
        "ask": ["Bash", "WebFetch", "SendMessage", "Edit", "Write", "mcp__rayban__pc_new_session"],
        "deny": [f"{tool}({p})" for tool in ("Read", "Edit") for p in paths]}}


def _glob_re(pattern: str) -> str:
    return re.escape(pattern).replace(r"\*", r"[^\s\\/\"']*")


# Un nom de secret entier dans un chemin ou une commande : « .env », « @.env », « -T.env »,
# « .env>x », mais pas « .environnement », « process.env » ni l'exemple « .env.example ».
_SECRET_RE = re.compile(
    r"(?:(?<![\w.-])|(?<=\s-[A-Za-z]))(?!\.env\.(?:example|sample|template)(?![\w.-]))(?:"
    + "|".join(_glob_re(n) for n in (*SECRET_DIRS, *SECRET_FILES)) + r")(?![\w-])", re.IGNORECASE)


# -- commandes ------------------------------------------------------------------

_FORBIDDEN = [(re.compile(p, re.IGNORECASE), why) for p, why in (
    (r"\brm\b[^;|&\n]*\s-(?:-r[a-z]*|[a-z]*r)", "effacer un dossier entier"),
    (r"\b(?:remove-item|ri|rm|del|erase|rd|rmdir)\b[^;|&\n]*\s-r(?:ecurse|ec|e)?\b", "effacer un dossier entier"),
    (r"\s-r(?:ecurse|ec|e)?\b[^;&\n]*\|\s*(?:remove-item|ri|rm|del)\b", "effacer un dossier entier"),
    # Sous Git Bash, les options de cmd s'écrivent « //s ».
    (r"\b(?:rd|rmdir|del|erase)\b[^;|&\n]*\s(?:/{1,2}[a-z])*/{1,2}s\b", "effacer un dossier entier"),
    (r"\brmtree\s*\(|\bfind\b[^;|\n]*\s-delete\b", "effacer un dossier entier"),
    (r"\bformat(?:\.com)?\s+[a-z]:|\bformat-volume\b|\bclear-disk\b|\bdiskpart\b|\bmkfs|\bdd\s+[^;|\n]*\bof=",
     "formater un disque"),
    (r"\bgit\b[^;|&\n]*\bpush\b[^;|&\n]*(?:--force|--mirror|--delete|\s-[a-z]*[fd]\b|\s\+|\s:)",
     "écraser l'historique en ligne"),
    (r"\bgit\b[^;|&\n]*\b(?:reset\b[^;|&\n]*--hard|clean\b[^;|&\n]*\s-(?:-force|[a-z]*f))",
     "perdre du travail non enregistré"),
    (r"\b(?:powershell|pwsh)\b[^\n;|&]*\s-e(?:nc|ncodedcommand|c)?\s+[a-z0-9+/=]{16,}"
     r"|\bfrombase64string\b|\bbase64\s+(?:-d|--decode)\b", "lancer une commande cachée"),
    (r"\|\s*(?:sudo\s+)?(?:\S*/)?(?:ba|z|da)?sh\b|\b(?:ba|z|da)?sh\s+<\(|\biex\b|\binvoke-expression\b"
     r"|\b(?:curl|wget|iwr|irm)\b[^;&\n]*\|\s*(?:sudo\s+)?python[\d.]*\s*-?\s*(?:$|[;&|])",
     "lancer un programme venu d'ailleurs"),
    (r"\bvssadmin\b|\bbcdedit\b|\breg(?:\.exe)?\s+delete\b|\bcipher\s+/w", "abîmer Windows"),
    (r"\bshutdown(?:\.exe)?\s+(?:[-/]{1,2}[a-z]|now)|\bstop-computer\b|\brestart-computer\b", "éteindre l'ordinateur"),
)]

_RISKS = [(re.compile(p, re.IGNORECASE), what) for p, what in (
    (r"\b(?:rm|del|erase|rd|rmdir|unlink|remove-item|ri)\b|\bos\.remove\b|\bclear-content\b", "supprime des fichiers"),
    (r"\bgit\b[^;|&\n]*\bpush\b|\bgh\b[^;|&\n]*\b(?:create|merge|release|delete)\b|\b(?:npm|twine|docker)\s+(?:publish|upload|push)\b",
     "publie quelque chose sur Internet"),
    (r"\b(?:curl|wget|scp|sftp|ssh|invoke-webrequest|iwr|invoke-restmethod|irm|start-bitstransfer)\b|https?://",
     "communique avec Internet"),
    (r"\b(?:pip3?|npm|pnpm|yarn|winget|choco|scoop|apt|brew)\b[^;|&\n]*\b(?:install|add|i)\b|\bmsiexec\b", "installe un logiciel"),
    (r"\b(?:taskkill|stop-process|kill|pkill)\b", "arrête un programme"),
    (r"\bschtasks\b|\bsc\s+(?:create|config)\b|\breg(?:\.exe)?\s+add\b|\bset-executionpolicy\b", "change les réglages de Windows"),
    (r"\b(?:mv|move|move-item|ren|rename-item)\b", "déplace ou renomme des fichiers"),
    (r"(?<![0-9&>])>(?!&)|\b(?:set-content|out-file|tee)\b", "écrit dans un fichier"),
)]


def forbidden(tool: str, data: dict) -> str | None:
    """Raison du refus d'office, ou None. Au clavier, Claude Code reste libre de le faire."""
    data = data or {}
    if tool == "Bash":
        command = str(data.get("command") or "")
        for rx, why in _FORBIDDEN:
            if rx.search(command):
                return why
        return "toucher à un dossier de mots de passe" if _SECRET_RE.search(command) else None
    for key in ("file_path", "notebook_path", "path", "folder"):
        if data.get(key) and _SECRET_RE.search(str(data[key])):
            return "toucher à un dossier de mots de passe"
    return None


def risks(command: str) -> list[str]:
    return [what for rx, what in _RISKS if rx.search(command)]


def _short(text, size: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= size else text[: size - 1].rstrip() + "…"


_URL_RE = re.compile(r"[a-z][a-z0-9+.-]*://[^\s\"'`<>|)]+", re.IGNORECASE)


def _site(m: re.Match) -> str:
    try:
        return f"le site {urlsplit(m.group()).hostname or 'inconnu'}"
    except ValueError:
        return "un site inconnu"


def sayable(text) -> str:
    """Texte qu'on peut lire à voix haute SANS que le nettoyage des réponses n'en efface un bout.

    Il retire les adresses, le code entre accents graves et les signes * > | : dans une
    commande, c'est justement ce qu'il faut entendre (où ça part, où ça écrit).
    """
    text = _URL_RE.sub(_site, str(text or ""))
    for sign, word in (("`", " "), ("](", "] ("), ("*", " étoile "), ("|", " puis "), (">", " vers "), ("#", " dièse ")):
        text = text.replace(sign, word)
    return " ".join(text.split())


def _said(text, size: int) -> tuple[str, str]:
    """(texte dicible coupé à `size`, avertissement s'il en manque)."""
    clean = sayable(text)
    return _short(clean, size), " C'est plus long : la suite est à l'écran." if len(clean) > size else ""


def _place(path: str) -> tuple[str, str]:
    parts = [p for p in re.split(r"[\\/]", path.rstrip("\\/")) if p]  # chemin Windows ou POSIX
    return (parts[-1] if parts else "un fichier"), (parts[-2] if len(parts) > 1 else "")


def describe(tool: str, data: dict) -> str:
    """Phrase dite avant d'autoriser un outil : faite avec la vraie action, pas avec ce qu'en dit Claude."""
    data = data or {}
    if tool == "Bash":
        command = str(data.get("command") or "?")
        found = risks(command)
        warn = f"Attention, cette commande {' et '.join(found[:3])}. " if found else ""
        said, more = _said(command, 90)
        why = f" Claude explique : {_said(data['description'], 60)[0]}." if data.get("description") else ""
        return f"{warn}Je vais lancer une commande : {said}.{more}{why}"
    if tool in ("Edit", "Write", "NotebookEdit"):
        name, folder = _place(str(data.get("file_path") or data.get("notebook_path") or ""))
        verb = "créer ou remplacer entièrement" if tool == "Write" else "modifier"
        return f"Je vais {verb} le fichier {name}{f', dans le dossier {folder}' if folder else ''}."
    if tool in ("Read", "Glob", "Grep"):
        name, folder = _place(str(data.get("file_path") or data.get("path") or data.get("pattern") or ""))
        return f"Je vais lire {name}{f', dans {folder}' if folder else ''}, en dehors des dossiers autorisés."
    if tool == "WebFetch":
        url = urlsplit(str(data.get("url") or ""))
        extra = " Attention, l'adresse contient beaucoup de texte." if len(url.path) + len(url.query) > 120 else ""
        return f"Je vais ouvrir une page du site {url.hostname or 'inconnu'}.{extra}"
    if tool == "mcp__rayban__pc_new_session":
        folder = _place(str(data.get("folder") or "?"))[0]
        edits = " Elle pourra modifier les fichiers sans te demander." if data.get("allow_edits") else ""
        said, more = _said(data.get("prompt"), 160)
        return (f"J'ouvre une nouvelle session Claude dans le projet {folder}, avec la demande : "
                f"{said}.{more}{edits}")
    if tool == "SendMessage":
        said, more = _said(data.get("message"), 400)
        return f"J'envoie à la session {data.get('to') or '?'} : {said}.{more}"
    return f"Je vais utiliser l'outil {tool.replace('mcp__rayban__', '').replace('_', ' ')}."


def detail(tool: str, data: dict) -> str:
    """Ce qui s'affiche à l'écran du PC pendant la question : l'action complète."""
    data = data or {}
    if tool == "Bash":
        return str(data.get("command") or "")
    return "\n".join(f"{k} : {v}" for k, v in data.items() if v not in (None, ""))


# -- oui / non --------------------------------------------------------------------

# Expressions d'accord, les plus longues d'abord ; la phrase doit être faite SEULEMENT de ça.
_YES = ("pas de problemes", "pas de probleme", "pas de soucis", "pas de souci", "mais oui", "no problem", "je suis d accord", "tu peux y aller", "vas y", "allez y",
        "fais le", "fais ca", "je confirme", "je valide", "je veux bien", "volontiers", "c est bon", "c est ca", "c est d accord", "bien sur",
        "tout a fait", "ca marche", "d accord", "do it", "go ahead", "affirmatif", "exactement", "exact", "parfait",
        "confirme", "confirm", "valide", "ouais", "okay", "oui", "ok", "yes", "yep", "yeah", "sure", "go")
_FILLER = ("s il te plait", "s il vous plait", "stp", "merci", "claude", "please", "tres bien", "bien",
           "allez", "alors", "euh", "ben", "bah", "oh", "ah", "eh", "bon", "la", "lance", "envoie", "maintenant")
_YES_RE = re.compile(r"\b(?:" + "|".join(_YES) + r")\b")
_FILLER_RE = re.compile(r"\b(?:" + "|".join(_FILLER) + r")\b")
_NO = {"non", "nan", "no", "nope", "not", "annule", "annuler", "stop", "arrete", "arreter", "pas", "jamais", "rien",
       "mais", "attends", "attend", "attendez", "wait", "sauf", "ne", "n", "refuse", "laisse", "but", "don"}


# « C'est bon, merci » et « ok merci » servent aussi à décliner : il faut un accord franc.
_FRANK_RE = re.compile(r"\b(?:oui|ouais|yes|vas y|allez y|fais le|je confirme|je valide|d accord)\b")


def is_yes(text: str) -> bool | None:
    """True = oui clair, False = non ou réserve (« oui mais attends »), None = pas compris."""
    norm = normalize(text)
    rest, found = _YES_RE.subn(" ", norm)
    if set(rest.split()) & _NO:
        return False
    if "merci" in norm.split() and not _FRANK_RE.search(norm):
        return None
    return True if found and not _FILLER_RE.sub(" ", rest).split() else None
