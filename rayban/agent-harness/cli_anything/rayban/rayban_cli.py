"""cli-anything-rayban : piloter des lunettes Ray-Ban Meta depuis la ligne de commande.

Les lunettes sont jointes via l'app iPhone « RayBan Bridge » (SDK Meta Wearables
Device Access Toolkit), voir docs/bridge-protocol.md.
"""

from __future__ import annotations

import json
import threading
import os
import shlex
import sys
from pathlib import Path

import click

from cli_anything.rayban import __version__
from cli_anything.rayban.core import audio as audio_core
from cli_anything.rayban.core import brain as brain_core
from cli_anything.rayban.core import camera as camera_core
from cli_anything.rayban.core import config as config_core
from cli_anything.rayban.core import device as device_core
from cli_anything.rayban.core import notify as notify_core
from cli_anything.rayban.core import talk as talk_core
from cli_anything.rayban.utils.rayban_backend import BridgeClient, BridgeError

CONTEXT_SETTINGS = {"help_option_names": ["-h", "--help"]}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_cfg(ctx: click.Context) -> dict:
    return config_core.resolve(ctx.obj.get("overrides"))


def make_client(ctx: click.Context) -> BridgeClient:
    cfg = get_cfg(ctx)
    return BridgeClient(cfg["url"], cfg["token"], timeout=ctx.obj.get("timeout", 20.0))


def emit(ctx: click.Context, data, human: str | None = None) -> None:
    if ctx.obj.get("json"):
        click.echo(json.dumps(data, indent=2, ensure_ascii=False, default=str))
    elif human is not None:
        click.echo(human)
    elif isinstance(data, dict):
        for k, v in data.items():
            if isinstance(v, (dict, list)):
                v = json.dumps(v, ensure_ascii=False)
            click.echo(f"{k}: {v}")
    else:
        click.echo(str(data))


def run(ctx: click.Context, fn, human=None):
    """Exécute fn(), affiche le résultat, convertit les erreurs en sortie claire."""
    try:
        data = fn()
    except BridgeError as e:
        if ctx.obj.get("json"):
            click.echo(json.dumps(e.to_dict(), indent=2, ensure_ascii=False))
        else:
            click.secho(f"Erreur {e.code} : {e.message}", fg="red", err=True)
        if ctx.obj.get("in_repl"):
            return None
        sys.exit(2)
    emit(ctx, data, human(data) if human else None)
    return data


# ---------------------------------------------------------------------------
# Groupe racine
# ---------------------------------------------------------------------------

@click.group(context_settings=CONTEXT_SETTINGS, invoke_without_command=True)
@click.option("--json", "as_json", is_flag=True, help="Sortie JSON (pour les agents).")
@click.option("--url", default=None, help="Adresse du pont, ex. http://192.168.1.20:8790")
@click.option("--token", default=None, help="Jeton affiché dans l'app iPhone.")
@click.option("--timeout", default=20.0, show_default=True, help="Délai réseau (s).")
@click.version_option(__version__, prog_name="cli-anything-rayban")
@click.pass_context
def cli(ctx, as_json, url, token, timeout):
    """Piloter des lunettes Ray-Ban Meta (caméra, micro, haut-parleur).

    Sans sous-commande : ouvre le mode interactif (REPL).
    """
    ctx.ensure_object(dict)
    ctx.obj.setdefault("json", as_json)
    if as_json:
        ctx.obj["json"] = True
    ctx.obj.setdefault("overrides", {})
    if url:
        ctx.obj["overrides"]["url"] = url
    if token:
        ctx.obj["overrides"]["token"] = token
    ctx.obj["timeout"] = timeout
    if ctx.invoked_subcommand is None:
        ctx.invoke(repl)


@cli.command()
@click.pass_context
def status(ctx):
    """État du pont, de l'enregistrement Meta AI, des lunettes et du flux."""
    def human(st):
        dev = st.get("device") or {}
        stream = st.get("stream") or {}
        lines = [
            f"Pont        : {st.get('app')} v{st.get('version')} (protocole {st.get('protocol')})",
            f"Meta AI     : {st.get('registration')}",
            f"Lunettes    : {'connectées' if dev.get('connected') else 'non connectées'}"
            f" ({dev.get('name') or '?'})",
            f"Session     : {st.get('session')}",
            f"Flux caméra : {stream.get('state')} {stream.get('resolution') or ''}"
            f" {str(stream.get('fps') or '') + ' fps' if stream.get('fps') else ''}",
            f"Sortie son  : {st.get('audio_route')}",
        ]
        lines += [f"⚠ {p}" for p in st.get("problems", [])]
        if not st.get("problems"):
            lines.append("✓ prêt")
        return "\n".join(lines)
    run(ctx, lambda: device_core.status(make_client(ctx)), human)


# ---------------------------------------------------------------------------
# config
# ---------------------------------------------------------------------------

@cli.group()
def config():
    """Adresse du pont, jeton, dossier des captures, langue."""


@config.command("show")
@click.pass_context
def config_show(ctx):
    """Affiche la configuration effective (jeton masqué)."""
    run(ctx, lambda: config_core.masked(get_cfg(ctx)))


@config.command("set")
@click.option("--url", default=None, help="http://<ip-iphone>:8790")
@click.option("--token", default=None, help="Jeton affiché dans l'app.")
@click.option("--captures-dir", default=None, help="Dossier où ranger photos et audio.")
@click.option("--lang", default=None, help="Langue (fr-FR, en-US…).")
@click.option("--brain", type=click.Choice(brain_core.BRAINS), default=None,
              help="Cerveau par défaut du mode conversation.")
@click.option("--claude-model", default=None, help="haiku, sonnet, opus…")
@click.option("--ollama-model", default=None, help="Modèle local (voir `ollama list`).")
@click.option("--ollama-url", default=None, help="Adresse d'Ollama.")
@click.option("--claude-access", type=click.Choice(config_core.ACCESS), default=None,
              help="web : recherche web seule. pc : vue, fichiers, commandes confirmées, sessions.")
@click.option("--claude-dirs", default=None,
              help="Dossiers lisibles en mode pc, séparés par « ; ».")
@click.option("--notify-min-seconds", default=None, type=int,
              help="Annoncer la fin d'une session seulement après N secondes de travail.")
@click.option("--voice", default=None,
              help="iphone, piper:<voix> (ex. piper:fr_FR-tom-medium) ou server:<url> (voix clonée).")
@click.option("--voice-start", default=None,
              help="Commande qui lance le serveur de voix ; talk l'utilise si la voix est arrêtée.")
@click.option("--voice-effect", type=click.Choice(["jarvis", "none"]), default=None,
              help="Effet sur la voix du PC : jarvis (grave, façon IA) ou none.")
@click.option("--sleep-mic", type=click.Choice(["app", "glasses", "phone"]), default=None,
              help="Micro de talk en veille : glasses, ou phone (la musique n'est pas coupée).")
@click.option("--stt", default=None,
              help="Transcription : whisper (sur le PC, plus fiable), whisper:<modèle> ou iphone.")
@click.option("--voice-check", type=click.Choice(["on", "off"]), default=None,
              help="on : ignorer les phrases qui ne sont pas ta voix (après « voice enroll »).")
@click.option("--voice-threshold", default=None, type=click.FloatRange(0, 1),
              help="Ressemblance minimale avec ta voix (défaut 0.45 ; plus haut = plus strict).")
@click.pass_context
def config_set(ctx, url, token, captures_dir, lang, brain, claude_model, ollama_model, ollama_url,
               claude_access, claude_dirs, notify_min_seconds, voice, voice_effect, sleep_mic, stt,
               voice_check, voice_threshold, voice_start):
    """Enregistre des valeurs dans le fichier de configuration."""
    updates = {"url": url, "token": token, "captures_dir": captures_dir, "lang": lang,
               "brain": brain, "claude_model": claude_model, "ollama_model": ollama_model,
               "ollama_url": ollama_url, "claude_access": claude_access, "claude_dirs": claude_dirs,
               "notify_min_seconds": None if notify_min_seconds is None else str(notify_min_seconds),
               "voice": voice, "voice_effect": voice_effect, "sleep_mic": sleep_mic, "stt": stt,
               "voice_check": voice_check, "voice_start": voice_start,
               "voice_threshold": None if voice_threshold is None else str(voice_threshold)}
    updates = {k: v for k, v in updates.items() if v is not None}
    if voice is not None:
        from cli_anything.rayban.core import voice as voice_core
        try:
            voice_core.parse(voice)
        except voice_core.VoiceError as e:
            raise click.BadParameter(str(e), param_hint="--voice") from e
    if not updates:
        raise click.UsageError("Rien à enregistrer : passe au moins une option.")

    def do():
        config_core.save(updates)
        return config_core.masked(config_core.resolve())
    run(ctx, do)


@config.command("test")
@click.pass_context
def config_test(ctx):
    """Vérifie que le pont répond et que le jeton est accepté."""
    def do():
        client = make_client(ctx)
        ping = client.ping()
        client.status()  # route authentifiée : valide le jeton
        return {"ok": True, "url": client.base, **ping}
    run(ctx, do, lambda d: f"✓ pont joignable ({d['url']}), jeton accepté")


# ---------------------------------------------------------------------------
# camera
# ---------------------------------------------------------------------------

@cli.group()
def camera():
    """Caméra des lunettes."""


@camera.command("photo")
@click.option("-o", "--out", default=None, help="Fichier de sortie (.jpg).")
@click.option("--timeout", "timeout_s", default=15.0, show_default=True)
@click.pass_context
def camera_photo(ctx, out, timeout_s):
    """Prend une photo avec les lunettes et l'enregistre."""
    run(ctx, lambda: camera_core.photo(make_client(ctx), get_cfg(ctx)["captures_dir"],
                                       out, timeout_s),
        lambda d: f"✓ photo {d['width']}x{d['height']} → {d['path']}")


@camera.command("snapshot")
@click.option("-o", "--out", default=None, help="Fichier de sortie (.jpg).")
@click.pass_context
def camera_snapshot(ctx, out):
    """Récupère la dernière image du flux vidéo (le flux doit tourner)."""
    run(ctx, lambda: camera_core.snapshot(make_client(ctx), get_cfg(ctx)["captures_dir"], out),
        lambda d: f"✓ image {d['width']}x{d['height']} → {d['path']}")


@camera.group("stream")
def camera_stream():
    """Démarrer / arrêter le flux vidéo."""


@camera_stream.command("start")
@click.option("--resolution", type=click.Choice(camera_core.RESOLUTIONS), default="medium",
              show_default=True)
@click.option("--fps", type=click.Choice([str(f) for f in camera_core.FPS_VALUES]),
              default="15", show_default=True)
@click.pass_context
def camera_stream_start(ctx, resolution, fps):
    """Démarre le flux caméra (idempotent)."""
    run(ctx, lambda: camera_core.stream_start(make_client(ctx), resolution, int(fps)))


@camera_stream.command("stop")
@click.pass_context
def camera_stream_stop(ctx):
    """Arrête le flux caméra (idempotent)."""
    run(ctx, lambda: camera_core.stream_stop(make_client(ctx)))


# ---------------------------------------------------------------------------
# audio
# ---------------------------------------------------------------------------

@cli.group()
def audio():
    """Micro et haut-parleur des lunettes."""


@audio.command("listen")
@click.option("-s", "--seconds", default=5.0, show_default=True, help="Durée (1-60 s).")
@click.option("--lang", default=None, help="Langue de transcription (défaut : config).")
@click.option("--source", type=click.Choice(audio_core.SOURCES), default="auto",
              show_default=True)
@click.option("--no-transcribe", is_flag=True, help="Enregistrer sans transcrire.")
@click.option("--no-save", is_flag=True, help="Ne pas garder le fichier WAV.")
@click.option("-o", "--out", default=None, help="Fichier WAV de sortie.")
@click.pass_context
def audio_listen(ctx, seconds, lang, source, no_transcribe, no_save, out):
    """Écoute le micro N secondes et renvoie la transcription."""
    cfg = get_cfg(ctx)
    run(ctx, lambda: audio_core.listen(make_client(ctx), seconds, lang or cfg["lang"],
                                       cfg["captures_dir"], source, not no_transcribe,
                                       not no_save, out),
        lambda d: f"« {d.get('transcript') or ''} »  ({d.get('source')}, "
                  f"{d.get('seconds')} s{', ' + d['path'] if d.get('path') else ''})")


@audio.command("say")
@click.argument("text", nargs=-1, required=True)
@click.option("--lang", default=None, help="Voix (défaut : config).")
@click.option("--rate", default=0.5, show_default=True, help="Débit 0.0-1.0.")
@click.pass_context
def audio_say(ctx, text, lang, rate):
    """Fait dire TEXT dans les haut-parleurs des lunettes."""
    cfg = get_cfg(ctx)
    run(ctx, lambda: audio_core.say(make_client(ctx), " ".join(text), lang or cfg["lang"], rate),
        lambda d: f"✓ dit ({d.get('duration_s')} s, sortie {d.get('audio_route')}, voix "
                  f"{d.get('voice', 'iphone')})" + (f" — {d['voice_fallback']}" if d.get("voice_fallback") else ""))


# ---------------------------------------------------------------------------
# voice : voix personnalisée fabriquée sur le PC
# ---------------------------------------------------------------------------

@cli.group()
def voice():
    """Voix personnalisée (Piper sur le PC, jouée par l'iPhone dans les lunettes)."""


@voice.command("install")
@click.argument("name", default="fr_FR-tom-medium")
@click.pass_context
def voice_install(ctx, name):
    """Télécharge la voix Piper NAME (défaut fr_FR-tom-medium) et la choisit."""
    from cli_anything.rayban.core import voice as voice_core

    def do():
        try:
            path = voice_core.install(name)
        except voice_core.VoiceError as e:
            raise BridgeError("voice_unavailable", str(e)) from e
        config_core.save({"voice": f"piper:{name}"})
        return {"installed": str(path), "voice": f"piper:{name}"}
    run(ctx, do, lambda d: f"✓ voix installée et choisie : {d['voice']}")


ENROLL_PHRASES = (
    "Dis une phrase normale, par exemple ce que tu fais en ce moment.",
    "Encore une, par exemple : Claude, combien de farine pour quatre personnes ?",
    "Une autre, un peu plus longue, comme si tu parlais à quelqu'un.",
    "Dernière : dis ce que tu veux pendant quelques secondes.",
)


@voice.command("enroll")
@click.option("--phrases", default=4, type=click.IntRange(2, 4), show_default=True)
@click.pass_context
def voice_enroll(ctx, phrases):
    """Enregistre ta voix (une fois) pour ignorer la télé, les vidéos et les autres."""
    from cli_anything.rayban.core import audio as audio_core, speaker
    import base64 as b64

    def do():
        if not speaker.available():
            raise click.ClickException("Installe d'abord : pip install sherpa-onnx")
        cfg = get_cfg(ctx)
        client = make_client(ctx)
        recs = []
        try:
            for i in range(phrases):
                audio_core.say(client, ENROLL_PHRASES[i], cfg["lang"])
                data = audio_core.listen_phrase(client, cfg["lang"], 12, 1.2, 8, "auto", [], True,
                                                keep_audio=True)
                if data.get("audio_wav_b64"):
                    recs.append(b64.b64decode(data["audio_wav_b64"]))
                if not ctx.obj.get("json"):
                    click.echo(f"phrase {i + 1} : {data.get('transcript') or '(rien compris)'}")
        finally:
            try:
                client.post_json("/mic/close", {}, timeout=8)
            except BridgeError:
                pass
        result = speaker.enroll(recs)
        audio_core.say(client, "C'est noté, je reconnais ta voix.", cfg["lang"])
        config_core.save({"voice_check": "on"})
        return {**result, "voice_check": "on"}
    run(ctx, do, lambda d: f"✓ voix enregistrée ({d['phrases']} phrases), vérification activée")


@voice.command("forget")
@click.pass_context
def voice_forget(ctx):
    """Efface l'empreinte de ta voix et coupe la vérification."""
    from cli_anything.rayban.core import speaker

    def do():
        gone = speaker.forget()
        config_core.save({"voice_check": "off"})
        return {"deleted": gone, "voice_check": "off"}
    run(ctx, do, lambda d: "✓ empreinte effacée" if d["deleted"] else "Aucune empreinte enregistrée.")


@voice.command("try")
@click.argument("text", nargs=-1)
@click.option("--voice", "spec", default=None, help="Voix à essayer (défaut : config).")
@click.option("--effect", type=click.Choice(["jarvis", "none"]), default=None)
@click.option("--out", type=click.Path(dir_okay=False), default=None,
              help="Écrit un WAV au lieu de jouer dans les lunettes.")
@click.pass_context
def voice_try(ctx, text, spec, effect, out):
    """Essaie la voix : dans les lunettes, ou dans un fichier avec --out."""
    from cli_anything.rayban.core import voice as voice_core
    cfg = get_cfg(ctx)
    sentence = " ".join(text) or "Bonjour. Tous les systèmes sont opérationnels."
    spec = spec or cfg.get("voice", "iphone")
    effect = effect or cfg.get("voice_effect", "jarvis")

    def do():
        if out:
            try:
                data = voice_core.synthesize(sentence, spec, effect)
            except voice_core.VoiceError as e:
                raise BridgeError("voice_unavailable", str(e)) from e
            Path(out).write_bytes(data)
            return {"path": str(Path(out).resolve()), "voice": spec, "effect": effect}
        return audio_core.speak(make_client(ctx), sentence, cfg["lang"], 0.5, spec, effect)
    run(ctx, do, lambda d: f"✓ {d.get('path') or 'joué dans les lunettes'} (voix {d.get('voice')})")


# ---------------------------------------------------------------------------
# talk
# ---------------------------------------------------------------------------

def is_admin() -> bool:
    """Programme lancé « en tant qu'administrateur » (Windows) ou root."""
    try:
        if sys.platform == "win32":
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except (AttributeError, OSError):
        return False


def talk_printer(ctx):
    """Affiche les événements de la conversation (une ligne JSON chacun avec --json)."""
    def emit(kind, **data):
        if ctx.obj.get("json"):
            click.echo(json.dumps({"event": kind, **data}, ensure_ascii=False))
            return
        who = {b.name: b.label for b in (brain_core.ClaudeBrain, brain_core.OllamaBrain)}.get(
            data.get("brain"), "")
        text = data.get("text", "")
        line = {
            "ready": f"{who} {'écoute' if data.get('awake') else 'attend son nom'}. "
                     "« Claude, … » ou « Ollama, … » pour choisir, « stop » pour finir.",
            "heard": f"toi : {text}",
            "answer": f"{who} : {text}",
            "info": f"({text})",
            "sleep": "(en veille : dis « Claude » ou « Ollama » pour reprendre)",
            "error": f"⚠ {text}",
            "warning": text,
            "confirm": f"? {text} (oui / non)",
            "detail": f"  action exacte : {text}",
            "confirmed": f"✓ confirmé : {text}",
            "refused": f"✗ refusé{' : ' + text if text else ''}",
            "message": f"✉ {text}",
        }.get(kind)
        if line:
            click.echo(line)
    return emit


@cli.command()
@click.option("--brain", type=click.Choice(brain_core.BRAINS), default=None,
              help="Cerveau au démarrage (défaut : config).")
@click.option("--claude-model", default=None, help="haiku, sonnet, opus…")
@click.option("--ollama-model", default=None, help="Modèle local.")
@click.option("--lang", default=None, help="Langue (défaut : config).")
@click.option("--always-name", is_flag=True,
              help="Exiger « Claude » ou « Ollama » au début de chaque phrase.")
@click.option("--silence", default=1.2, show_default=True, help="Silence qui finit la phrase (s).")
@click.option("--max-seconds", default=30.0, show_default=True, help="Durée max d'une phrase.")
@click.option("--idle-exit", default=0, help="Quitter après N écoutes vides (0 = jamais).")
@click.option("--keyboard", is_flag=True, help="Taper au lieu de parler (sans lunettes).")
@click.option("--access", type=click.Choice(config_core.ACCESS), default=None,
              help="Ce que Claude peut faire : web, ou pc (vue, fichiers, commandes, sessions).")
@click.option("--sleep-mic", type=click.Choice(["app", "glasses", "phone"]), default=None,
              help="Micro : app (choix fait dans l'app), glasses, ou phone (belle musique).")
@click.pass_context
def talk(ctx, brain, claude_model, ollama_model, lang, always_name, silence, max_seconds,
         idle_exit, keyboard, access, sleep_mic):
    """Discuter à voix haute avec Claude ou le modèle local, dans les lunettes."""
    cfg = get_cfg(ctx)
    for key, val in (("brain", brain), ("claude_model", claude_model),
                     ("ollama_model", ollama_model), ("lang", lang), ("claude_access", access)):
        if val:
            cfg[key] = val
    if cfg["brain"] not in brain_core.BRAINS:
        raise click.UsageError(f"Cerveau inconnu : {cfg['brain']} ({', '.join(brain_core.BRAINS)})")

    def do():
        emit = talk_printer(ctx)
        io = talk_core.KeyboardIO() if keyboard else talk_core.GlassesIO(
            make_client(ctx), cfg["lang"], max_seconds, silence,
            sleep_mic=sleep_mic or cfg.get("sleep_mic", "app"), stt_spec=cfg.get("stt") or "",
            voice_check=str(cfg.get("voice_check", "off")).lower() in ("on", "1", "true", "yes"),
            voice_threshold=float(cfg.get("voice_threshold") or 0.45),
            log=lambda m: emit("warning", text=m))
        conv = talk_core.Conversation(io, brain_core.make_brains(cfg), cfg["brain"], always_name,
                                      emit, idle_exit, inbox=notify_core.take)
        with notify_core.talk_session():
            try:
                if not keyboard:
                    if is_admin():
                        io.log("⚠ Fenêtre ouverte en administrateur : tes autres sessions Claude ne pourront pas "
                               "répondre, et les commandes acceptées à la voix auraient tous les droits. "
                               "Ferme-la et relance dans un PowerShell normal.")
                    # En même temps que la voix : la première phrase n'attend plus Whisper.
                    ears = threading.Thread(target=io.warm, daemon=True)
                    ears.start()
                    if not ctx.obj.get("json") and str(cfg.get("voice", "")).startswith("server:"):
                        click.echo("Préparation de la voix… (environ 1 minute, jusqu'à 4 la première fois après un démarrage du PC)")
                    from cli_anything.rayban.core import voice_server
                    voice_server.reset()
                    if why := io.prepare_voice():
                        io.log(f"⚠ voix choisie indisponible, voix générique de l'iPhone : {why}")
                if not keyboard:
                    ears.join()
                    io.beep()  # prêt : on peut parler
                result = conv.run()
            except KeyboardInterrupt:
                result = {"turns": conv.turns, "brain": conv.current}
            finally:
                if not keyboard:
                    io.close()
        return {"event": "end", **result}

    if ctx.obj.get("json"):  # une ligne par événement, la dernière comprise
        try:
            click.echo(json.dumps(do(), ensure_ascii=False))
        except BridgeError as e:
            click.echo(json.dumps({"event": "end", **e.to_dict()}, ensure_ascii=False))
            if not ctx.obj.get("in_repl"):
                sys.exit(2)
    else:
        run(ctx, do, lambda d: f"Fin ({d['turns']} réponse(s)).")


# ---------------------------------------------------------------------------
# notify : alertes des sessions Claude Code dans les lunettes
# ---------------------------------------------------------------------------

@cli.group()
def notify():
    """Alertes dans les lunettes quand une session Claude Code finit ou attend."""


@notify.command("install")
@click.pass_context
def notify_install(ctx):
    """Ajoute les hooks dans ~/.claude/settings.json (pour toutes les sessions)."""
    run(ctx, notify_core.install,
        lambda d: f"✓ hooks ajoutés dans {d['settings']} ({', '.join(d['events'])}).\n"
                  "Les nouvelles sessions Claude Code les utiliseront.")


@notify.command("uninstall")
@click.pass_context
def notify_uninstall(ctx):
    """Retire nos hooks de ~/.claude/settings.json (les autres restent)."""
    run(ctx, notify_core.uninstall, lambda d: f"✓ {d['removed']} hook(s) retiré(s) de {d['settings']}.")


@notify.command("say")
@click.argument("text", nargs=-1, required=True)
@click.pass_context
def notify_say(ctx, text):
    """Envoie une alerte (dite tout de suite, ou par le mode conversation s'il tourne)."""
    msg = " ".join(text)
    run(ctx, lambda: {"text": msg, "via": notify_core.deliver(msg)},
        lambda d: f"✓ alerte {'confiée au mode conversation' if d['via'] == 'inbox' else 'dite'}.")


@notify.command("hook", hidden=True)
def notify_hook():
    """Appelé par Claude Code (JSON du hook sur l'entrée standard). Ne fait jamais échouer."""
    try:
        payload = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        cfg = config_core.resolve()
        try:
            min_s = float(cfg.get("notify_min_seconds") or notify_core.MIN_SECONDS)
        except ValueError:
            min_s = notify_core.MIN_SECONDS
        if text := notify_core.from_hook(payload, min_s):
            notify_core.log(f"{text} -> {notify_core.deliver(text)}")
    except Exception as e:  # noqa: BLE001 - un hook ne doit jamais gêner Claude Code
        try:
            notify_core.log(f"échec : {type(e).__name__}: {e}")
        except Exception:  # noqa: BLE001
            pass
    sys.exit(0)


# ---------------------------------------------------------------------------
# REPL
# ---------------------------------------------------------------------------

REPL_HELP = {
    "status": "État du pont et des lunettes",
    "config show | set --url U --token T | test": "Configuration",
    "camera photo [-o f.jpg]": "Prendre une photo",
    "camera snapshot": "Dernière image du flux",
    "camera stream start|stop": "Flux vidéo",
    "audio listen [-s 5]": "Écouter + transcrire",
    "audio say <texte>": "Parler dans les lunettes",
    "talk [--brain claude|ollama] [--access web|pc] [--keyboard]": "Discuter à voix haute",
    "notify install | uninstall | say <texte>": "Alertes des sessions Claude Code",
    "help / quit": "Aide / quitter",
}


@cli.command(hidden=True)
@click.pass_context
def repl(ctx):
    """Mode interactif."""
    from cli_anything.rayban.utils.repl_skin import ReplSkin

    skin = ReplSkin("rayban", version=__version__)
    skin.print_banner()
    session = skin.create_prompt_session()
    while True:
        try:
            line = skin.get_input(session, project_name="lunettes")
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        if line in ("quit", "exit", "q"):
            break
        if line in ("help", "?"):
            skin.help(REPL_HELP)
            continue
        try:
            args = shlex.split(line)
        except ValueError as e:
            skin.error(str(e))
            continue
        obj = dict(ctx.obj, in_repl=True)
        try:
            cli.main(args=args, prog_name="rayban", obj=obj, standalone_mode=False)
        except click.exceptions.UsageError as e:
            skin.error(e.format_message())
        except click.exceptions.Exit:
            pass
        except SystemExit:
            pass
        except Exception as e:  # noqa: BLE001 - le REPL ne doit pas mourir
            skin.error(f"{type(e).__name__}: {e}")
    skin.print_goodbye()


def main():
    # Windows + Python 3.10 : sortie redirigée en cp1252 → accents cassés pour les agents.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    cli(obj={})


if __name__ == "__main__":
    main()
