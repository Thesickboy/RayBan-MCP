"""Faux pont RayBan Bridge : imite l'app iPhone selon docs/bridge-protocol.md.

Sert aux tests et à essayer la CLI / le MCP sans iPhone ni lunettes.
ATTENTION : ce n'est PAS les lunettes. Les images sont générées (mire + heure),
l'audio est un bip, la transcription est fixe.

    python -m cli_anything.rayban.tests.mock_bridge --port 8790 --token test
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import struct
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RES = {"low": (360, 640), "medium": (504, 896), "high": (720, 1280)}
MOCK_TRANSCRIPT = "bonjour depuis le faux pont"


def make_jpeg(width: int, height: int, label: str) -> bytes:
    from PIL import Image, ImageDraw  # dépendance de test uniquement

    img = Image.new("RGB", (width, height), (30, 40, 60))
    d = ImageDraw.Draw(img)
    for i, color in enumerate([(200, 60, 60), (60, 200, 60), (60, 60, 200), (220, 200, 60)]):
        d.rectangle([i * width // 4, 0, (i + 1) * width // 4, height // 3], fill=color)
    d.text((20, height // 2), f"MOCK RAYBAN\n{label}\n{time.strftime('%H:%M:%S')}",
           fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def make_wav(seconds: float, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(seconds * rate)
        w.writeframes(b"".join(
            struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(n)))
    return buf.getvalue()


class MockState:
    def __init__(self, token: str, connected: bool = True, registered: bool = True,
                 camera_available: bool = True, time_scale: float = 0.0,
                 phrases: list[str] | None = None):
        self.token = token
        self.connected = connected
        self.registered = registered
        self.camera_available = camera_available
        self.time_scale = time_scale  # 0 = répond tout de suite (tests)
        self.phrases = phrases  # dites une par une, puis silence ; None = phrase fixe
        self.listens: list[dict] = []
        self.stream = "stopped"
        self.resolution = "medium"
        self.fps = 15
        self.photos = 0
        self.said: list[str] = []
        self.lock = threading.Lock()

    def status(self) -> dict:
        streaming = self.stream == "streaming"
        return {
            "app": "rayban-bridge", "protocol": 1, "version": "mock",
            "registration": "registered" if self.registered else "available",
            "device": {"connected": self.connected,
                       "name": "Ray-Ban Meta (mock)" if self.connected else None},
            "session": "started" if self.connected and self.registered else "none",
            "stream": {"state": self.stream,
                       "resolution": self.resolution if streaming else None,
                       "fps": self.fps if streaming else None,
                       "last_frame_age_ms": 40 if streaming else None},
            "camera_available": self.camera_available,
            "audio_route": "glasses" if self.connected else "phone",
        }


def make_handler(state: MockState):
    class Handler(BaseHTTPRequestHandler):
        server_version = "RayBanBridgeMock/1"

        def log_message(self, *a):  # silencieux
            pass

        # -- utilitaires --
        def _send(self, code: int, body: bytes, ctype: str, headers: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for k, v in (headers or {}).items():
                self.send_header(k, str(v))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj: dict):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def _err(self, code: int, err: str, msg: str):
            self._json(code, {"error": {"code": err, "message": msg}})

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not n:
                return {}
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {"__invalid__": True}

        def _authed(self) -> bool:
            if self.headers.get("Authorization") != f"Bearer {state.token}":
                self._err(401, "unauthorized", "Jeton absent ou invalide.")
                return False
            return True

        def _ready_for_camera(self) -> bool:
            if not state.registered:
                self._err(409, "not_registered", "App non enregistrée auprès de Meta AI.")
                return False
            if not state.connected:
                self._err(409, "no_device", "Aucune paire de lunettes connectée.")
                return False
            if not state.camera_available:
                self._err(409, "camera_unavailable",
                          "Caméra indisponible (capacité Hotspot absente ?).")
                return False
            return True

        # -- routes --
        def do_GET(self):
            if self.path == "/v1/ping":
                return self._json(200, {"app": "rayban-bridge", "protocol": 1})
            if not self._authed():
                return
            if self.path == "/v1/status":
                return self._json(200, state.status())
            if self.path == "/v1/frame":
                if state.stream != "streaming":
                    return self._err(409, "no_frame", "Le flux caméra ne tourne pas.")
                w, h = RES[state.resolution]
                return self._send(200, make_jpeg(w, h, "frame"), "image/jpeg",
                                  {"X-Frame-Age-Ms": 40, "X-Width": w, "X-Height": h})
            self._err(404, "not_found", self.path)

        def do_POST(self):
            if not self._authed():
                return
            body = self._body()
            if body.get("__invalid__"):
                return self._err(400, "bad_request", "JSON invalide.")
            if self.path == "/v1/stream/start":
                if not self._ready_for_camera():
                    return
                res = body.get("resolution", "medium")
                fps = body.get("fps", 15)
                if res not in RES or fps not in (2, 7, 15, 24, 30):
                    return self._err(400, "bad_request", "résolution ou fps invalide")
                state.stream, state.resolution, state.fps = "streaming", res, fps
                return self._json(200, {"stream": state.status()["stream"]})
            if self.path == "/v1/stream/stop":
                state.stream = "stopped"
                return self._json(200, {"stream": state.status()["stream"]})
            if self.path == "/v1/photo":
                if not self._ready_for_camera():
                    return
                with state.lock:
                    state.photos += 1
                w, h = 1440, 2560  # photo plus grande que le flux
                time.sleep(0.5 * state.time_scale)
                return self._send(200, make_jpeg(w, h, f"photo #{state.photos}"),
                                  "image/jpeg", {"X-Width": w, "X-Height": h})
            if self.path == "/v1/listen":
                sec = body.get("seconds", 5)
                if not isinstance(sec, (int, float)) or not 1 <= sec <= 60:
                    return self._err(400, "bad_request", "seconds doit être entre 1 et 60")
                source = body.get("source", "auto")
                if source not in ("auto", "glasses", "bluetooth"):
                    return self._err(400, "bad_request", "source invalide")
                if source == "auto":
                    source = "bluetooth" if state.connected else "phone"
                elif not state.connected:
                    return self._err(409, "no_device", "Aucun micro Bluetooth des lunettes.")
                else:
                    source = "bluetooth"
                state.listens.append(body)
                if state.phrases is None:
                    text = MOCK_TRANSCRIPT
                else:
                    with state.lock:
                        text = state.phrases.pop(0) if state.phrases else ""
                if body.get("until_silence"):  # dure le temps de la phrase, pas `seconds`
                    sec = min(sec, len(text) / 14 + body.get("silence_s", 1.2)) if text \
                        else body.get("wait_s", 8)
                time.sleep(sec * state.time_scale)
                if not body.get("include_audio", True):
                    return self._json(200, {"transcript": text, "lang": body.get("lang", "fr-FR"),
                                            "source": source, "seconds": float(sec),
                                            "speech": bool(text), "sample_rate": 16000})
                return self._json(200, {
                    "speech": bool(text),
                    "transcript": text if body.get("transcribe", True) else "",
                    "lang": body.get("lang", "fr-FR"), "source": source,
                    "seconds": float(sec), "sample_rate": 16000,
                    "audio_wav_b64": base64.b64encode(make_wav(sec)).decode()})
            if self.path == "/v1/say":
                text = (body.get("text") or "").strip()
                if not text:
                    return self._err(400, "bad_request", "texte vide")
                state.said.append(text)
                dur = round(len(text) / 14, 2)
                time.sleep(dur * state.time_scale)
                return self._json(200, {"spoken": True, "duration_s": dur,
                                        "audio_route": state.status()["audio_route"]})
            self._err(404, "not_found", self.path)

    return Handler


def start(port: int = 0, token: str = "test", host: str = "127.0.0.1", **kw):
    """Démarre le faux pont dans un thread. Renvoie (server, state, url)."""
    state = MockState(token, **kw)
    server = ThreadingHTTPServer((host, port), make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, state, f"http://{host}:{server.server_address[1]}"


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--token", default="test")
    ap.add_argument("--no-camera", action="store_true",
                    help="Simule l'absence de capacité Hotspot (compte Apple gratuit).")
    ap.add_argument("--realtime", action="store_true",
                    help="Attend vraiment la durée d'écoute / de parole.")
    ap.add_argument("--phrase", action="append", default=None,
                    help="Phrase « entendue » (répétable, dans l'ordre, puis silence).")
    a = ap.parse_args()
    server, _, url = start(a.port, a.token, a.host, camera_available=not a.no_camera,
                           time_scale=1.0 if a.realtime else 0.0, phrases=a.phrase)
    print(f"Faux pont RayBan Bridge sur {url} (jeton : {a.token}). Ctrl+C pour arrêter.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    main()
