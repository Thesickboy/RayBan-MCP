"""Changement de réseau (WiFi ↔ 4G) et voix clonée lancée automatiquement."""

import json
import socket
import sys
import threading

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from cli_anything.rayban.core import talk as talk_core, voice_server
from cli_anything.rayban.core.voice import VoiceError
from cli_anything.rayban.utils import rayban_backend as backend
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError


@pytest.fixture
def server():
    """Fabrique de petits serveurs JSON : server({"/chemin": réponse})."""
    started = []

    def make(routes, status=200):
        class H(BaseHTTPRequestHandler):
            def _go(self):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                found = self.path in routes
                body = json.dumps(routes.get(self.path, {"erreur": "Introuvable"})).encode()
                self.send_response(status if found else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            do_GET = do_POST = _go

            def log_message(self, *a):
                pass
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        started.append(srv)
        return f"http://127.0.0.1:{srv.server_port}"
    yield make
    for s in started:
        s.shutdown()
        s.server_close()


@pytest.fixture(autouse=True)
def _voice_reset():
    voice_server.reset()
    yield
    voice_server.reset()


PING = {"/v1/ping": {"app": "rayban-bridge", "protocol": 1}, "/v1/say": {"spoken": True}}


@pytest.mark.parametrize("error", [requests.exceptions.ConnectTimeout("wifi parti"),
                                   requests.exceptions.ConnectionError("NewConnectionError")])
def test_wifi_to_mobile_switches_address(server, monkeypatch, error):
    c = BridgeClient(f"http://127.0.0.1:1;{server(PING)}", "x", timeout=3)
    c._base = c.bases[0]  # était en WiFi
    real = c._session.request

    def request(method, url, **kw):
        if ":1/" in url:
            raise error
        return real(method, url, **kw)
    monkeypatch.setattr(c._session, "request", request)
    assert c.post_json("/say", {"text": "x"}) == {"spoken": True}
    assert c.base == c.bases[1]


def test_read_timeout_is_not_replayed_but_address_is_forgotten(server, monkeypatch):
    c = BridgeClient(f"http://127.0.0.1:1;{server(PING)}", "x", timeout=3)
    c._base = c.bases[0]
    calls = []

    def request(*a, **k):
        calls.append(a)
        raise requests.exceptions.ReadTimeout("muet")
    monkeypatch.setattr(c._session, "request", request)
    with pytest.raises(BridgeError) as e:
        c.post_json("/say", {"text": "x"})
    assert e.value.code == "timeout" and len(calls) == 1 and c._base is None


def test_suspended_app_is_named(monkeypatch):
    monkeypatch.setattr(backend, "PICK_TIMEOUT", 0.4)
    with socket.socket() as s:  # accepte la connexion, ne répond jamais : app en pause
        s.bind(("127.0.0.1", 0))
        s.listen()
        with pytest.raises(BridgeError) as e:
            BridgeClient(f"127.0.0.1:1;127.0.0.1:{s.getsockname()[1]}", "x").ping()
    assert e.value.code == "unreachable" and "en pause" in e.value.message


def test_voice_port_taken_by_another_program(server):
    url = server({"/": {}})
    assert voice_server.health(url) == "foreign"
    with pytest.raises(VoiceError, match="autre programme"):
        voice_server.ensure(url, "peu importe")


def test_voice_ready_needs_no_launch(server, monkeypatch):
    monkeypatch.setattr(voice_server, "_spawn", lambda c: pytest.fail("ne doit rien lancer"))
    assert voice_server.ensure(server({"/health": {"ready": True}}), "x") == "ready"


def test_voice_gpu_full_and_missing_command(monkeypatch):
    monkeypatch.setattr(voice_server, "free_gpu_mb", lambda: 500)
    with pytest.raises(VoiceError, match="carte graphique"):
        voice_server.ensure("http://127.0.0.1:1", "x")
    with pytest.raises(VoiceError, match="voice-start"):
        voice_server.ensure("http://127.0.0.1:1", "")


def _command(tmp_path, body):
    script = tmp_path / "srv.py"
    script.write_text(body, encoding="utf-8")
    return f'"{sys.executable}" "{script}"'


def test_voice_is_started_then_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_server, "LOG", tmp_path / "v.log")
    monkeypatch.setattr(voice_server, "free_gpu_mb", lambda: None)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    cmd = _command(tmp_path, f"""
from http.server import *
class H(BaseHTTPRequestHandler):
    def do_GET(s):
        s.send_response(200); s.end_headers(); s.wfile.write(b'{{"ready": true}}')
HTTPServer(("127.0.0.1", {port}), H).serve_forever()""")
    url = f"http://127.0.0.1:{port}"
    try:
        assert voice_server.ensure(url, cmd, wait_s=20, poll_s=0.1) == "ready"
    finally:
        voice_server.stop()
    assert voice_server.health(url, timeout=1) != "ready"


def test_voice_crash_gives_the_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(voice_server, "LOG", tmp_path / "v.log")
    monkeypatch.setattr(voice_server, "free_gpu_mb", lambda: None)
    with pytest.raises(VoiceError, match="CUDA out of memory"):
        voice_server.ensure("http://127.0.0.1:1", _command(tmp_path, "raise SystemExit('CUDA out of memory')"),
                            wait_s=20, poll_s=0.1)


def test_generic_voice_is_announced_once_and_revived(monkeypatch):
    logs, revived = [], threading.Event()
    io = talk_core.GlassesIO(object(), "fr-FR", log=logs.append)
    monkeypatch.setattr(io, "prepare_voice", lambda: revived.set() or "")
    monkeypatch.setattr(talk_core.audio, "say", lambda *a: {"voice": "iphone", "voice_fallback": "arrêtée"})
    io.say("Bonjour.")
    io.say("Encore.")
    assert len(logs) == 1 and "arrêtée" in logs[0] and revived.wait(2)


def test_close_closes_the_mic(monkeypatch):
    posts = []

    class Client:
        def post_json(self, path, body, timeout=None):
            posts.append(path)
            return {}
    talk_core.GlassesIO(Client(), "fr-FR").close()
    assert posts == ["/mic/close"]


def test_mic_off_waits_without_quitting(monkeypatch):
    monkeypatch.setattr(talk_core.time, "sleep", lambda s: None)

    class IO:
        n = 0

        def listen(self, cue=True):
            self.n += 1
            if self.n < 4:
                raise BridgeError("mic_off", "Micro coupé", 409)
            return "stop"

        def say(self, text):
            pass

    class B:
        label = "Claude"
        wait_phrase = ""

        def warm(self):
            pass
    events = []
    conv = talk_core.Conversation(IO(), {"claude": B()}, "claude", emit=lambda k, **d: events.append(k))
    conv.run()
    assert events.count("error") == 1


def test_connection_cut_in_the_middle_of_the_answer(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()

        def half():
            conn, _ = s.accept()
            conn.recv(4096)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n{")
            conn.close()
        threading.Thread(target=half, daemon=True).start()
        c = BridgeClient(f"127.0.0.1:1;127.0.0.1:{s.getsockname()[1]}", "x", timeout=5)
        c._base = c.bases[1]
        with pytest.raises(BridgeError) as e:
            c.post_json("/say", {"text": "x"})
    assert e.value.code == "unreachable" and c._base is None


def test_empty_addresses_are_not_configured():
    with pytest.raises(BridgeError) as e:
        BridgeClient(" ; ", "x")
    assert e.value.code == "not_configured"


def test_nothing_is_started_after_stop(monkeypatch):
    monkeypatch.setattr(voice_server, "_spawn", lambda c: pytest.fail("ne doit rien lancer"))
    voice_server.stop()
    with pytest.raises(VoiceError, match="arrêt"):
        voice_server.ensure("http://127.0.0.1:1", "x")


def test_film_mode_does_not_outlive_the_conversation():
    posts = []

    class Client:
        def post_json(self, path, body, timeout=None):
            posts.append((path, body.get("mic")))
            return {"wake_listening": False}
    io = talk_core.GlassesIO(Client(), "fr-FR")
    assert io.film(True) and io.mic_open is False
    io.close()
    assert posts[-2:] == [("/mic/close", None), ("/wake_mic", "glasses")]


def test_film_timeout_tells_the_user():
    class Client:
        def post_json(self, path, body, timeout=None):
            return {"wake_listening": False}
    told = []
    io = talk_core.GlassesIO(Client(), "fr-FR")
    io.on_film_timeout = lambda: told.append(1)
    io._film_over()
    assert told == [1]
