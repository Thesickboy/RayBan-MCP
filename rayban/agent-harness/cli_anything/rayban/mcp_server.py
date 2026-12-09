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
    return (f"Dit en {res.get('duration_s')} s (sortie audio : {res.get('audio_route')}).")


def main():
    mcp.run("stdio")


if __name__ == "__main__":
    main()
