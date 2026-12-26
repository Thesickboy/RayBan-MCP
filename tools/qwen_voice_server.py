"""Petit serveur de voix clonée (Qwen3-TTS accéléré) pour les lunettes.

Le modèle reste chargé en mémoire : la première phrase après le démarrage prend
~15 s (préparation de la carte graphique), les suivantes sortent plus vite qu'elles
ne se disent (petit modèle 0.6B, carte NVIDIA).

Installation (environnement Python à part, il impose transformers 5.15) :

    python -m venv .venv-voix
    .venv-voix/Scripts/pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124
    .venv-voix/Scripts/pip install faster-qwen3-tts soundfile "transformers==5.15.1"

Lancement :

    .venv-voix/Scripts/python tools/qwen_voice_server.py --ref ma-voix.wav \
        --ref-text "Le texte exact dit dans ma-voix.wav." --port 8795

Puis, côté lunettes : cli-anything-rayban config set --voice server:http://127.0.0.1:8795

API : GET /health → {"ready": bool}; POST /tts {"text": "...", "language": "French"} → audio/wav.
N'écoute que sur 127.0.0.1 par défaut : rien n'est exposé au réseau.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ref", required=True, help="WAV de la voix à imiter (5 à 15 s)")
    ap.add_argument("--ref-text", required=True, help="texte exact dit dans --ref")
    ap.add_argument("--model", default="Qwen/Qwen3-TTS-12Hz-0.6B-Base")
    ap.add_argument("--language", default="French")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8795)
    args = ap.parse_args()

    state = {"ready": False}
    engine: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send(200, json.dumps(state).encode(), "application/json")
            else:
                self._send(404, b"{}", "application/json")

        def do_POST(self) -> None:
            if self.path != "/tts":
                return self._send(404, b"{}", "application/json")
            if not state["ready"]:
                return self._send(503, b'{"error":"voix en cours de chargement"}', "application/json")
            try:
                n = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(n) or b"{}")
                text = str(req.get("text") or "").strip()
                if not text:
                    return self._send(400, b'{"error":"text vide"}', "application/json")
                t = time.time()
                wav = engine["tts"](text[:1500], str(req.get("language") or args.language))
                print(f"{time.time() - t:.1f} s : {text[:60]}", flush=True)
                self._send(200, wav, "audio/wav")
            except Exception as e:  # le client retombe sur une autre voix
                self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")

        def log_message(self, *a) -> None:
            pass

    class Server(ThreadingHTTPServer):
        daemon_threads = True
        # Sous Windows, « reuse » laisserait deux serveurs prendre le même port sans erreur.
        allow_reuse_address = os.name != "nt"

    # Le port est pris AVANT le chargement (~1 min) : un second lancement s'arrête tout de suite,
    # et /health répond « pas encore prête » au lieu de sembler arrêté.
    server = Server((args.host, args.port), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    import numpy as np
    import soundfile as sf
    import torch
    from faster_qwen3_tts import FasterQwen3TTS

    lock = threading.Lock()
    t0 = time.time()
    model = FasterQwen3TTS.from_pretrained(args.model, dtype=torch.float32)
    model.warmup(prefill_len=100)

    def tts(text: str, language: str) -> bytes:
        # Le mode « streaming » est celui qu'accélèrent les CUDA graphs : la génération
        # d'un bloc (generate_voice_clone) est 2 à 3 fois plus lente. On recolle les morceaux.
        with lock:  # une seule génération à la fois sur la carte graphique
            parts, sr = [], 24000
            for chunk, sr, _timing in model.generate_voice_clone_streaming(
                    text=text, language=language, ref_audio=args.ref, ref_text=args.ref_text,
                    chunk_size=12):
                parts.append(np.asarray(chunk).reshape(-1))
        buf = io.BytesIO()
        sf.write(buf, np.concatenate(parts) if parts else np.zeros(1), sr, format="WAV", subtype="PCM_16")
        return buf.getvalue()

    engine["tts"] = tts
    tts("Bonjour. Je suis prêt.", args.language)  # 1re génération lente : on la fait maintenant
    state["ready"] = True
    print(f"voix prête en {time.time() - t0:.0f} s sur http://{args.host}:{args.port}", flush=True)
    while thread.is_alive():
        thread.join(1)


if __name__ == "__main__":
    main()
