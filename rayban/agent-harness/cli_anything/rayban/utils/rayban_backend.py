"""Backend : client HTTP du pont RayBan Bridge (l'app iPhone).

C'est le "vrai logiciel" de ce harnais : les lunettes ne sont joignables que par
l'app iPhone qui embarque le SDK Meta Wearables. Ce module ne réimplémente rien,
il parle au pont selon docs/bridge-protocol.md et échoue clairement s'il est
injoignable.
"""

from __future__ import annotations

import queue
import socket
import threading
from dataclasses import dataclass
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection

PROTOCOL_VERSION = 1
DEFAULT_PORT = 8790
PICK_TIMEOUT = 5.0  # choix d'adresse : toutes essayées en même temps (la 4G peut être lente)
CONNECT_TIMEOUT = 6.0  # établir la connexion ; l'attente de la réponse est réglée à part

UNREACHABLE_HINT = (
    "Pont RayBan Bridge injoignable. Vérifie que : 1) l'app RayBan Bridge est "
    "ouverte sur l'iPhone ; 2) le PC et l'iPhone sont sur le même réseau, ou "
    "reliés par Tailscale (VPN activé sur les deux) ; 3) l'adresse est la bonne (`cli-anything-rayban config set --url "
    "http://<ip-iphone>:8790 --token <jeton>`)."
)
SUSPENDED_HINT = (
    "L'iPhone est joignable, mais l'app RayBan Bridge ne répond pas : iOS l'a mise en pause "
    "ou elle est bloquée. Ouvre-la un instant sur l'iPhone."
)


class BridgeError(RuntimeError):
    """Erreur renvoyée par le pont ou liée à la connexion."""

    def __init__(self, code: str, message: str, http_status: int | None = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.http_status = http_status

    def to_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message,
                          "http_status": self.http_status}}


class _KeepAliveAdapter(HTTPAdapter):
    """Détecte en ~25 s une connexion morte (WiFi quitté) au lieu d'attendre toute la réponse."""

    def init_poolmanager(self, *args, **kwargs):
        options = [*HTTPConnection.default_socket_options, (socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
        for name, value in (("TCP_KEEPIDLE", 10), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
            if hasattr(socket, name):
                options.append((socket.IPPROTO_TCP, getattr(socket, name), value))
        super().init_poolmanager(*args, socket_options=options, **kwargs)


@dataclass
class BinaryResponse:
    data: bytes
    content_type: str
    headers: dict[str, str]


class BridgeClient:
    def __init__(self, url: str, token: str | None = None, timeout: float = 20.0):
        # Plusieurs adresses possibles, séparées par « ; » : la première qui répond est
        # gardée (ex. la box à la maison, puis Tailscale dehors).
        self.bases = [self._normalize(u) + "/v1" for u in (url or "").replace(",", ";").split(";")
                      if u.strip()]
        if not self.bases:
            raise BridgeError(
                "not_configured",
                "Adresse du pont non configurée. Lance `cli-anything-rayban config set "
                "--url http://<ip-iphone>:8790 --token <jeton>` (adresse et jeton "
                "affichés dans l'app iPhone), ou définis RAYBAN_BRIDGE_URL.",
            )
        self._base: str | None = self.bases[0] if len(self.bases) == 1 else None
        self.token = token or ""
        self.timeout = timeout
        self._session = requests.Session()
        self._session.mount("http://", _KeepAliveAdapter())

    @staticmethod
    def _normalize(url: str) -> str:
        url = url.strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
        if url.count(":") == 1:  # pas de port précisé
            url = f"{url}:{DEFAULT_PORT}"
        return url

    @property
    def base(self) -> str:
        """Adresse retenue (la choisit au premier appel s'il y en a plusieurs)."""
        if self._base is None:
            self._base = self._pick()
        return self._base

    def _pick(self) -> str:
        """Essaie toutes les adresses à la fois et garde la première qui répond."""
        asleep = False
        answers: queue.Queue[tuple[str, str]] = queue.Queue()
        for b in self.bases:  # fils « daemon » : une adresse morte ne retarde pas la fin du programme
            threading.Thread(target=lambda b=b: answers.put(self._probe(b)), daemon=True).start()
        for _ in self.bases:
            candidate, state = answers.get()
            if state == "ok":
                return candidate
            asleep = asleep or state == "asleep"
        raise BridgeError("unreachable", (SUSPENDED_HINT if asleep else UNREACHABLE_HINT)
                          + f" Adresses essayées : {', '.join(b[:-3] for b in self.bases)}.")

    @staticmethod
    def _probe(candidate: str) -> tuple[str, str]:
        """"ok", "asleep" (connexion acceptée par iOS mais app muette) ou "down"."""
        try:
            r = requests.get(candidate + "/ping", timeout=(PICK_TIMEOUT, PICK_TIMEOUT))
            return candidate, "ok" if r.ok and r.json().get("app") == "rayban-bridge" else "down"
        except requests.exceptions.ReadTimeout:
            return candidate, "asleep"
        except (requests.exceptions.RequestException, ValueError, AttributeError):
            return candidate, "down"

    def _forget_base(self) -> None:
        if len(self.bases) > 1:
            self._base = None

    # -- bas niveau -------------------------------------------------------
    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/json, image/jpeg"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def _request(self, method: str, path: str, json_body: dict | None = None,
                 timeout: float | None = None, _retry: bool = False) -> requests.Response:
        read = timeout or self.timeout
        base = self.base
        try:
            resp = self._session.request(
                method, base + path, json=json_body, headers=self._headers(),
                timeout=(min(CONNECT_TIMEOUT, read), read),
            )
        except requests.exceptions.ReadTimeout as e:
            # Demande peut-être déjà exécutée (photo, phrase dite) : ne pas la refaire, mais
            # rechoisir l'adresse la prochaine fois (l'iPhone a pu passer du WiFi à la 4G).
            self._forget_base()
            raise BridgeError("timeout", f"Le pont n'a pas répondu à temps ({path}).") from e
        except requests.exceptions.ConnectionError as e:
            # ConnectTimeout compris : l'ancienne adresse (WiFi de la maison) ne mène plus nulle part.
            self._forget_base()
            never_sent = isinstance(e, requests.exceptions.ConnectTimeout) or "NewConnectionError" in repr(e)
            if len(self.bases) > 1 and not _retry and (never_sent or method == "GET"):
                return self._request(method, path, json_body, timeout, _retry=True)
            raise BridgeError("unreachable", UNREACHABLE_HINT) from e
        except requests.exceptions.RequestException as e:  # coupure au milieu de la réponse
            self._forget_base()
            raise BridgeError("unreachable", UNREACHABLE_HINT) from e
        if resp.status_code >= 400:
            code, message = "http_error", resp.text[:300] or resp.reason
            try:
                err = resp.json().get("error", {})
                code = err.get("code", code)
                message = err.get("message", message)
            except ValueError:
                pass
            raise BridgeError(code, message, resp.status_code)
        return resp

    def get_json(self, path: str, timeout: float | None = None) -> dict:
        return self._json(self._request("GET", path, timeout=timeout))

    def post_json(self, path: str, body: dict | None = None,
                  timeout: float | None = None) -> dict:
        return self._json(self._request("POST", path, body or {}, timeout=timeout))

    def _json(self, resp: requests.Response) -> dict:
        try:
            return resp.json()
        except ValueError as e:  # réponse tronquée
            self._forget_base()
            raise BridgeError("unreachable", UNREACHABLE_HINT) from e

    def fetch_binary(self, method: str, path: str, body: dict | None = None,
                     timeout: float | None = None) -> BinaryResponse:
        resp = self._request(method, path, body, timeout=timeout)
        return BinaryResponse(resp.content, resp.headers.get("Content-Type", ""),
                              dict(resp.headers))

    # -- routes du protocole ----------------------------------------------
    def ping(self) -> dict:
        data = self.get_json("/ping", timeout=5)
        if data.get("app") != "rayban-bridge":
            raise BridgeError("wrong_server",
                              f"Ce serveur n'est pas un pont RayBan Bridge : {data!r}")
        if data.get("protocol") != PROTOCOL_VERSION:
            raise BridgeError(
                "protocol_mismatch",
                f"Protocole du pont = {data.get('protocol')}, CLI = {PROTOCOL_VERSION}. "
                "Mets à jour l'app iPhone ou la CLI.")
        return data

    def status(self) -> dict:
        return self.get_json("/status")

    def stream_start(self, resolution: str = "medium", fps: int = 15) -> dict:
        return self.post_json("/stream/start", {"resolution": resolution, "fps": fps},
                              timeout=45)

    def stream_stop(self) -> dict:
        return self.post_json("/stream/stop")

    def frame(self) -> BinaryResponse:
        return self.fetch_binary("GET", "/frame")

    def photo(self, timeout_s: float = 15) -> BinaryResponse:
        return self.fetch_binary("POST", "/photo", {"timeout_s": timeout_s},
                                 timeout=timeout_s + 40)

    def listen(self, seconds: float, lang: str, transcribe: bool, source: str) -> dict:
        return self.post_json(
            "/listen",
            {"seconds": seconds, "lang": lang, "transcribe": transcribe, "source": source},
            timeout=seconds + 40,
        )

    def listen_phrase(self, max_seconds: float, silence_s: float, wait_s: float, lang: str,
                      source: str, hints: list[str], cue: bool = True,
                      include_audio: bool = False) -> dict:
        return self.post_json(
            "/listen",
            {"seconds": max_seconds, "lang": lang, "transcribe": True, "source": source,
             "until_silence": True, "silence_s": silence_s, "wait_s": wait_s,
             "hints": hints, "include_audio": include_audio, "cue": cue},
            timeout=wait_s + max_seconds + 25,
        )

    def wake(self, words: list[str], lang: str, hints: list[str], silence_s: float, wait_s: float,
             max_seconds: float, timeout_s: float, cue: bool = True, include_audio: bool = True) -> dict:
        """Écoute continue : attend le mot de réveil puis la demande (pont récent)."""
        return self.post_json(
            "/wake",
            {"words": words, "lang": lang, "hints": hints, "silence_s": silence_s, "wait_s": wait_s,
             "max_seconds": max_seconds, "timeout_s": timeout_s, "cue": cue,
             "include_audio": include_audio},
            timeout=timeout_s + wait_s + max_seconds + 30,
        )

    def say(self, text: str, lang: str, rate: float) -> dict:
        # durée de lecture estimée large : ~12 caractères/s au pire
        return self.post_json("/say", {"text": text, "lang": lang, "rate": rate},
                              timeout=30 + len(text) / 6)
