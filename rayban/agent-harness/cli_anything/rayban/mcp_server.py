"""Serveur MCP « rayban » : expose les lunettes à Claude (ou tout client MCP).

Couche fine au-dessus des modules core/ de la CLI : même code, mêmes erreurs.
Lancement : `cli-anything-rayban-mcp` (stdio) ou
`python -m cli_anything.rayban.mcp_server`.
"""

from __future__ import annotations

from typing import Literal

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from cli_anything.rayban import __version__
from cli_anything.rayban.core import audio as audio_core
from cli_anything.rayban.core import camera as camera_core
from cli_anything.rayban.core import config as config_core
from cli_anything.rayban.core import device as device_core
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError

mcp = MCPServer(
    name="rayban",
    version=__version__,
    instructions=(
        "Accès aux lunettes Ray-Ban Meta portées par l'utilisateur, via son iPhone. "
        "glasses_look prend une photo de ce qu'il voit ; glasses_snapshot renvoie la "
        "dernière image du flux vidéo (démarre-le avec glasses_stream) ; glasses_listen "
        "écoute le micro et renvoie la transcription ; glasses_say parle dans les "
        "haut-parleurs des lunettes. En cas d'erreur, appelle glasses_status : le champ "
        "`problems` dit quoi corriger. Ne prends pas de photo ni n'écoute sans que "
        "l'utilisateur l'ait demandé : ce sont des capteurs portés sur le visage."
    ),
)


def _client() -> tuple[BridgeClient, dict]:
    cfg = config_core.resolve()
    try:
        return BridgeClient(cfg["url"], cfg["token"]), cfg
    except BridgeError as e:
        raise ToolError(f"[{e.code}] {e.message}") from e


def _call(fn):
    try:
        return fn()
    except BridgeError as e:
        raise ToolError(f"[{e.code}] {e.message}") from e


@mcp.tool(structured_output=False)
def glasses_status() -> str:
    """État des lunettes : pont iPhone joignable, enregistrement Meta AI, lunettes
    connectées, flux caméra, sortie audio, et liste des problèmes à corriger."""
    client, _ = _client()
    st = _call(lambda: device_core.status(client))
    import json
    return json.dumps(st, ensure_ascii=False, indent=2)


@mcp.tool(structured_output=False)
def glasses_look(timeout_s: float = 15) -> list:
    """Prend une photo avec la caméra des lunettes (ce que l'utilisateur voit) et
    la renvoie. La photo est aussi enregistrée sur le PC."""
    client, cfg = _client()
    res = _call(lambda: camera_core.photo(client, cfg["captures_dir"], None, timeout_s))
    return [Image(path=res["path"]),
            f"Photo {res['width']}x{res['height']} enregistrée : {res['path']}"]


@mcp.tool(structured_output=False)
def glasses_snapshot() -> list:
    """Renvoie la dernière image du flux vidéo des lunettes (plus rapide qu'une
    photo, qualité moindre). Le flux doit tourner : glasses_stream(action='start')."""
    client, cfg = _client()
    res = _call(lambda: camera_core.snapshot(client, cfg["captures_dir"]))
    age = res.get("frame_age_ms")
    return [Image(path=res["path"]),
            f"Image {res['width']}x{res['height']}"
            + (f", âgée de {age} ms" if age is not None else "")
            + f" : {res['path']}"]


@mcp.tool(structured_output=False)
def glasses_stream(action: Literal["start", "stop"],
                   resolution: Literal["low", "medium", "high"] = "medium",
                   fps: Literal[2, 7, 15, 24, 30] = 15) -> str:
    """Démarre ou arrête le flux vidéo de la caméra des lunettes. Le flux consomme
    la batterie des lunettes : arrête-le quand tu n'en as plus besoin."""
    client, _ = _client()
    if action == "start":
        res = _call(lambda: camera_core.stream_start(client, resolution, int(fps)))
    else:
        res = _call(lambda: camera_core.stream_stop(client))
    import json
    return json.dumps(res, ensure_ascii=False)


@mcp.tool(structured_output=False)
def glasses_listen(seconds: float = 5, lang: str | None = None,
                   source: Literal["auto", "glasses", "bluetooth"] = "auto") -> str:
    """Écoute le micro des lunettes pendant `seconds` secondes (1-60) et renvoie la
    transcription (faite sur l'iPhone). Le WAV est aussi enregistré sur le PC."""
    client, cfg = _client()
    res = _call(lambda: audio_core.listen(client, seconds, lang or cfg["lang"],
                                          cfg["captures_dir"], source))
    transcript = (res.get("transcript") or "").strip()
    head = f"Transcription ({res.get('source')}, {res.get('seconds')} s) : "
    body = f"« {transcript} »" if transcript else "(rien de reconnu)"
    tail = f"\nAudio : {res['path']}" if res.get("path") else ""
    return head + body + tail


@mcp.tool(structured_output=False)
def glasses_say(text: str, lang: str | None = None, rate: float = 0.5) -> str:
    """Fait dire `text` à voix haute dans les haut-parleurs des lunettes (synthèse
    vocale de l'iPhone). Répond une fois la phrase finie. Reste bref."""
    client, cfg = _client()
    res = _call(lambda: audio_core.say(client, text, lang or cfg["lang"], rate))
    said = f"Dit en {res.get('duration_s')} s (sortie audio : {res.get('audio_route')})."
    if res.get("voice_fallback"):
        said += f" Attention, voix générique de l'iPhone : {res['voice_fallback']}."
    return said


@mcp.tool(structured_output=False)
def pc_find_projects(query: str) -> str:
    """Cherche sur l'ordinateur les dossiers de projet dont le nom ressemble à `query`
    (« jarvis », « le projet pokz »), parmi les dossiers autorisés (`claude_dirs`)."""
    from cli_anything.rayban.core import sessions as sessions_core
    cfg = config_core.resolve()
    found = sessions_core.find_projects(query, config_core.dirs(cfg))
    if not found:
        return f"Aucun dossier ne ressemble à « {query} »."
    return "\n".join(str(p.path) for p in found)


@mcp.tool(structured_output=False)
def pc_new_session(folder: str, prompt: str, name: str | None = None,
                   report_back: bool = True, allow_edits: bool = False) -> str:
    """Ouvre une NOUVELLE session Claude Code dans une fenêtre visible de l'ordinateur.

    folder : chemin ou nom de projet (« Jarvis ») ; prompt : la demande de départ ;
    name : nom affiché (défaut « <dossier> <heure> ») ; report_back : la session envoie
    un résumé par SendMessage à « Lunettes » quand elle a fini ; allow_edits : la session
    modifie les fichiers sans demander (seulement si l'utilisateur l'a dit).
    Pour écrire ensuite à cette session : SendMessage avec son nom."""
    from cli_anything.rayban.core import sessions as sessions_core
    cfg = config_core.resolve()
    try:
        res = sessions_core.create_session(folder, prompt, config_core.dirs(cfg), name,
                                           report_back, allow_edits)
    except sessions_core.SessionError as e:
        raise ToolError(str(e)) from e
    return (f"Session « {res['name']} » ouverte dans {res['folder']}"
            + (" (modifications de fichiers autorisées)." if res["allow_edits"] else "."))


def main():
    mcp.run("stdio")


if __name__ == "__main__":
    main()
