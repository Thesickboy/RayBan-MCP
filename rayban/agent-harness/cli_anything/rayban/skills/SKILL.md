---
name: "cli-anything-rayban"
description: "Voir, écouter et parler à travers des lunettes Ray-Ban Meta : photo de ce que voit l'utilisateur, image du flux vidéo, écoute du micro avec transcription, synthèse vocale dans les haut-parleurs. Passe par l'app iPhone RayBan Bridge (SDK Meta Wearables) sur le réseau local."
---

# cli-anything-rayban

Pilote des lunettes **Ray-Ban Meta** depuis la ligne de commande. Les lunettes
sont jointes via l'app iPhone **RayBan Bridge** (SDK Meta Wearables Device Access
Toolkit) qui expose une petite API HTTP sur le WiFi local.

## Prérequis

- App RayBan Bridge ouverte au premier plan sur l'iPhone, lunettes connectées.
- PC et iPhone sur le même WiFi.
- `pip install -e rayban/agent-harness[mcp]` puis une fois :
  `cli-anything-rayban config set --url http://<ip-iphone>:8790 --token <jeton>`
  (adresse et jeton affichés dans l'app).

## Commandes

| Commande | Effet |
|---|---|
| `status` | Pont joignable ? Meta AI enregistré ? lunettes connectées ? flux ? + `problems` |
| `config show` / `config set --url --token --captures-dir --lang` / `config test` | Configuration |
| `camera photo [-o f.jpg] [--timeout 15]` | Photo par les lunettes, enregistrée en JPEG |
| `camera stream start [--resolution low\|medium\|high] [--fps 2\|7\|15\|24\|30]` | Démarre le flux vidéo (idempotent) |
| `camera snapshot [-o f.jpg]` | Dernière image du flux (le flux doit tourner) |
| `camera stream stop` | Arrête le flux (économise la batterie) |
| `audio listen [-s 5] [--lang fr-FR] [--source auto\|glasses\|bluetooth] [--no-transcribe] [--no-save]` | Écoute + transcription (faite sur l'iPhone) |
| `audio say <texte> [--lang fr-FR] [--rate 0.5]` | Parle dans les haut-parleurs des lunettes |
| `talk [--brain claude\|ollama] [--access web\|pc] [--always-name] [--keyboard]` | Conversation vocale avec Claude ou Ollama ; boucle jusqu'à « stop », avec `--json` une ligne JSON par événement. `--access pc` : vue, fichiers, commandes confirmées à la voix, sessions Claude Code. À lancer par l'utilisateur, pas par un agent |
| `notify say TEXTE` | Alerte dite dans les lunettes (ou lue par le mode conversation s'il tourne) |
| `voice install [VOIX]` / `voice try [TEXTE] [--out f.wav]` | Voix fabriquée sur le PC (Piper, effet « jarvis ») ; `config set --voice iphone` pour revenir à la voix de l'iPhone |
| `notify install` / `notify uninstall` | Ajoute / retire les hooks Claude Code qui annoncent « la session X a fini / attend ta réponse ». À lancer par l'utilisateur |

Sans sous-commande : mode interactif (REPL).

## Usage par un agent

- Toujours `--json` en premier argument : `cli-anything-rayban --json camera photo`.
- Succès : code 0 et un objet JSON (`path`, `width`, `height` pour les images ;
  `transcript`, `path`, `wav` pour l'audio).
- Échec : code 2 et `{"error": {"code": ..., "message": ...}}`. Codes utiles :
  `unreachable` (app fermée / autre WiFi), `not_configured`, `unauthorized`
  (jeton), `not_registered`, `no_device`, `permission_denied`,
  `camera_unavailable` (souvent : app signée sans capacité Hotspot → seul l'audio
  Bluetooth marche), `no_frame` (lancer `camera stream start`), `busy`, `timeout`.
- En cas d'échec, lancer `status --json` : `problems` dit quoi corriger.
- Les images sont des fichiers sur disque : lis le `path` renvoyé pour les voir.

## Serveur MCP

`cli-anything-rayban-mcp` (stdio) expose les mêmes opérations :
`glasses_status`, `glasses_look` (renvoie l'image), `glasses_snapshot`,
`glasses_stream`, `glasses_listen`, `glasses_say`, `pc_find_projects`, `pc_new_session` (ouvre une
nouvelle session Claude Code dans une fenêtre visible : à n'utiliser qu'à la demande de l'utilisateur).

## Respect de la vie privée

Ce sont des capteurs portés sur le visage. Ne prendre de photo ni écouter que
sur demande explicite de l'utilisateur.

## Exemples

```bash
cli-anything-rayban --json status
cli-anything-rayban --json camera photo -o regard.jpg
cli-anything-rayban --json camera stream start --resolution low --fps 7
cli-anything-rayban --json camera snapshot
cli-anything-rayban --json audio listen -s 6
cli-anything-rayban --json audio say "Le colis est arrivé"
```
