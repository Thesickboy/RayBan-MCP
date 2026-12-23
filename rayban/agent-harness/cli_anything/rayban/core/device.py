"""Introspection : le pont répond-il, les lunettes sont-elles prêtes ?"""

from __future__ import annotations

from cli_anything.rayban.utils.rayban_backend import BridgeClient


def status(client: BridgeClient) -> dict:
    client.ping()
    st = client.status()
    device = st.get("device") or {}
    stream = st.get("stream") or {}
    problems = []
    if st.get("registration") != "registered":
        problems.append("app non enregistrée auprès de Meta AI (bouton « Connecter » dans l'app)")
    if not device.get("connected"):
        problems.append("aucune paire de lunettes connectée (ouvre les branches, vérifie Meta AI)")
    if not st.get("camera_available", False):
        problems.append("caméra indisponible (voir camera_available dans l'app)")
    if st.get("background_audio") is False:  # absent = ancien pont, pas de reproche
        problems.append("audio d'arrière-plan coupé : rouvre l'app RayBan Bridge au premier plan "
                        "(sinon les alertes ne passent pas écran verrouillé)")
    st["ready"] = {
        "camera": not problems,
        "speak": True,
        "listen": True,
        "audio_route": st.get("audio_route"),
        "stream_state": stream.get("state"),
    }
    st["problems"] = problems
    return st
