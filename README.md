# RayBan-MCP

**Give Claude (or any AI agent) eyes, ears and a voice through your Ray-Ban Meta glasses.**

[Français](README.fr.md) · [Bridge protocol](docs/bridge-protocol.md) · [Agent skill](skills/cli-anything-rayban/SKILL.md)

Ask Claude *"what am I looking at?"*, *"listen for 10 seconds"* or *"tell me in my glasses when…"*,
and it uses the camera, microphone and speakers of your glasses.

```
 Ray-Ban Meta ──Bluetooth (or Wi-Fi)──▶ iPhone: "RayBan Bridge" app (Meta Wearables DAT SDK)
                                           │  small HTTP API on your local network
                                           ▼
 PC: cli-anything-rayban (CLI)  ──▶  MCP server "rayban"  ──▶  Claude Code / Claude Desktop / any MCP client
```

> ✅ **Status: early, but working on real glasses.** Tested in December 2026 on Ray-Ban Meta glasses
> with an iPhone, a **free Apple ID** and a Windows PC: status, speaker, microphone with
> transcription and **camera photos (1440×1080 over Bluetooth)** all work. Video streaming and the
> paid-account Wi-Fi build have not been tested on hardware yet. Test reports, issues and pull
> requests are very welcome (see [Contributing](#contributing)).

> Not affiliated with, endorsed by, or sponsored by Meta Platforms or Ray-Ban / EssilorLuxottica.
> "Ray-Ban" and "Meta" are trademarks of their respective owners.

---

## Table of contents

- [Features](#features)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Free vs paid Apple account](#free-vs-paid-apple-account)
- [Setup](#setup)
- [Usage](#usage)
- [Try it without glasses (mock bridge)](#try-it-without-glasses-mock-bridge)
- [Privacy and security](#privacy-and-security)
- [Troubleshooting](#troubleshooting)
- [Project layout](#project-layout)
- [Development](#development)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [Credits](#credits)
- [License](#license)

---

## Features

| Capability | MCP tool | CLI |
|---|---|---|
| Take a photo with the glasses camera (returned to the model as an image) | `glasses_look` | `camera photo` |
| Start / stop the live video stream | `glasses_stream` | `camera stream start\|stop` |
| Grab the latest frame of the stream (fast) | `glasses_snapshot` | `camera snapshot` |
| Record the glasses microphone + speech-to-text (on the iPhone) | `glasses_listen` | `audio listen` |
| Speak text through the glasses speakers (text-to-speech) | `glasses_say` | `audio say` |
| **Talk hands-free** with Claude or a local Ollama model, chosen by voice | | `talk` |
| …and let Claude see, use your computer (spoken confirmation) and talk to your Claude Code sessions | | `talk --access pc` |
| Hear in your glasses when a Claude Code session finishes or needs you | | `notify install` |
| Health check with a list of problems to fix | `glasses_status` | `status` |

Photos (JPEG) and recordings (WAV) are also saved on your computer.

## How it works

Meta offers no cloud API for the glasses. The official way in is the
[Meta Wearables Device Access Toolkit (DAT)](https://wearables.developer.meta.com/docs/develop/dat/getting-started-toolkit/),
a **mobile** SDK. So the project has three parts:

1. **`ios/` – RayBan Bridge**: a small SwiftUI app built on DAT 1.1.0. It talks to the glasses
   (camera over Bluetooth or the glasses' Wi-Fi, microphone and speakers over Bluetooth HFP) and exposes a
   token-protected HTTP API on port `8790` of your local network. The contract is in
   [`docs/bridge-protocol.md`](docs/bridge-protocol.md).
2. **`rayban/agent-harness/` – `cli-anything-rayban`**: a Python CLI that follows the
   [CLI-Anything](https://github.com/HKUDS/CLI-Anything) conventions (`--json` everywhere,
   interactive REPL, `SKILL.md`), so any agent that can run shell commands can drive the glasses.
3. **`cli-anything-rayban-mcp`**: an MCP server (stdio) built on the same core, for Claude Code,
   Claude Desktop or any other MCP client.

Since the bridge speaks plain HTTP, you can also call it from your own scripts, Home Assistant,
n8n, and so on.

## Requirements

- Ray-Ban Meta glasses supported by the Meta Wearables Device Access Toolkit, up to date and
  paired with the **Meta AI** app.
- An **iPhone** on iOS 17.2 or later. Android is not supported yet (see [Roadmap](#roadmap)).
- A computer (Windows, macOS or Linux) with **Python 3.10+**, on the **same local network** as the
  iPhone. A PC plugged into the router by cable works too: it does not need Wi-Fi of its own.
- A **GitHub account** to build the app with GitHub Actions (free). **No Mac needed.**
- To install the app: [Sideloadly](https://sideloadly.io) (Windows / macOS) or Xcode, and an Apple ID
  (a free one is enough).
- A free, **identity-verified Meta developer account** (required by Meta since December 9, 2026 to
  turn on developer mode, see [step 3](#3-meta-developer-account-and-developer-mode)). You must be 18 or older.

## Free vs paid Apple account

**A free Apple ID is enough for everything we have tested, camera included.**

| Feature | Free Apple ID (re-sign every 7 days) | Apple Developer Program |
|---|---|---|
| Speak in the glasses (`say`) | ✅ tested | ✅ |
| Microphone + transcription (`listen`) | ✅ tested (Bluetooth HFP) | ✅ |
| Photo (`look`) | ✅ tested over Bluetooth (1440×1080) | ✅ over Wi-Fi (not tested yet) |
| Video stream (`stream`, `snapshot`) | 🧪 over Bluetooth, not tested yet | ✅ over Wi-Fi (not tested yet) |

By default DAT streams the camera over the glasses' own Wi-Fi, which needs the iOS **Hotspot
Configuration** and **Access Wi-Fi Information** capabilities. Apple only grants them to members of
the paid [Apple Developer Program](https://developer.apple.com/programs/) (see Apple's
[capability table](https://developer.apple.com/help/account/reference/supported-capabilities-ios)).
The SDK also has an optional **Bluetooth Classic** camera link that needs no paid capability:
`RayBanBridge-gratuit.ipa` uses it. Meta recommends Wi-Fi for quality, and Apple would not accept the
Bluetooth link on the App Store, which does not matter for a personal install.

## Setup

### 1. Build the iPhone app (no Mac needed)

1. **Fork** this repository.
2. In your fork, open the **Actions** tab and enable workflows if GitHub asks.
3. Run **"iOS — compiler l'app RayBan Bridge"** (*Run workflow*). It also runs on every push that
   touches `ios/`.
4. When it is green, download the **`RayBanBridge-ipa`** artifact and unzip it. It contains two files:
   - `RayBanBridge-gratuit.ipa` for a **free Apple ID** (audio, experimental Bluetooth camera);
   - `RayBanBridge.ipa` for a **paid Apple Developer account** (camera over Wi-Fi).

The workflow runs on a GitHub-hosted macOS runner with Xcode 26.4+ (required by DAT). It generates
the Xcode project with [XcodeGen](https://github.com/yonaskolb/XcodeGen) from `ios/project.yml`,
builds without signing, then packages an ad-hoc signed IPA that Sideloadly re-signs with your
Apple ID.

> Have a Mac? `brew install xcodegen && cd ios && xcodegen generate`, open
> `RayBanBridge.xcodeproj`, pick your team and run it on your iPhone.

### 2. Install it on your iPhone

With **Sideloadly** (Windows or macOS):

1. Install Sideloadly. On Windows, also install iTunes and iCloud **from Apple's website**
   (not the Microsoft Store versions).
2. Plug the iPhone in over USB and trust the computer.
3. Drag the right IPA (`RayBanBridge-gratuit.ipa` with a free Apple ID) into Sideloadly, enter your Apple ID, click **Start**.
4. On the iPhone: *Settings › General › VPN & Device Management*, then trust your Apple ID.
5. If iOS asks, turn on *Settings › Privacy & Security › Developer Mode* and restart.

With a free Apple ID the app expires after **7 days**: repeat step 3 (your settings are kept).

> **Windows: Sideloadly does not see the iPhone?** This happens with the Microsoft Store iTunes.
> Uninstall it, install iTunes from Apple's website, then make sure *Apple Mobile Device Support* is
> installed (*Settings › Apps*). If it is missing, extract it from Apple's installer and install it:
> `iTunes64Setup.exe /extract` (run it in an empty folder), then open `AppleMobileDeviceSupport64.msi`.
> Unplug and replug the iPhone, and restart Sideloadly.

### 3. Meta developer account and developer mode

DAT is a developer preview: third-party apps only connect when developer mode is on in the Meta AI
app. **Since December 9, 2026, Meta only lets you turn it on once your developer account is verified
and linked to the Meta account of your phone.** It is free and takes about 15 minutes, done once
([Meta's guide](https://wearables.developer.meta.com/docs/develop/verification/)).

1. **Create a developer account**: go to the
   [sign-up page](https://wearables.developer.meta.com/signup/landing/). You are sent to
   `work.meta.com` to create a *Managed Meta Account* (separate from your Facebook / Instagram
   account), then asked to create an **organization**: an individual can create one, use your own name.
2. **Verify your identity**: in the [Developer Center](https://wearables.developer.meta.com/devcenter/),
   *Team › Verification › Verify my identity* (individual verification, run by Persona). You need a
   government photo ID and a live selfie; the account name must match the ID exactly. It usually
   takes a few minutes.
3. **Designate your test account**: *Team › Members*, click **Connect** on your row, enter the email
   of the **Meta account signed in to the Meta AI app on your iPhone**, click **Get link**, then open
   the link while signed in to that account and accept.
4. Optional: *New project* (a name and a description). Developer mode does not use the project
   settings (application ID, universal link), they are only needed to publish an app.
5. **On the iPhone**: open **Meta AI** › *Settings* › *App info*, tap the **version number 5 times**,
   then turn on **Developer mode**. The app now checks your verification before turning it on.

Keep the glasses firmware and the Meta AI app up to date (Meta lists Meta AI V302 and glasses V130 as
minimums for the latest toolkit).

### 4. Pair the glasses in RayBan Bridge

The app's interface is in French for now; the labels are given with a translation.

1. Tap **« Connecter les lunettes »** (*connect glasses*). Meta AI opens: approve, and you come back.
2. Tap **« Autoriser la caméra des lunettes »** (*allow camera*) and
   **« Autoriser micro + reconnaissance vocale »** (*allow microphone + speech recognition*).
3. Note the **URL** (`http://<iphone-ip>:8790`) and the **token** shown on screen.
   **« Copier la commande de configuration »** copies the ready-to-paste command.
4. Check that everything works with **« Dire « Le pont fonctionne » »** (says a test sentence in the glasses).
5. **Keep the app open in the foreground** (it keeps the screen awake on its own).

### 5. Install the CLI and MCP server on your computer

```bash
git clone https://github.com/Thesickboy/RayBan-MCP.git
cd RayBan-MCP
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS / Linux: source .venv/bin/activate
pip install -e "rayban/agent-harness[mcp]"

cli-anything-rayban config set --url http://192.168.1.20:8790 --token YOUR_TOKEN
cli-anything-rayban status
cli-anything-rayban audio say "Hello from my computer"
```

`status` tells you exactly what is missing (bridge unreachable, glasses not registered or not
connected, camera permission, …).

### 6. Connect it to Claude

**Claude Code**

```bash
# Windows (adjust the path to your clone)
claude mcp add rayban --scope user -- C:\path\to\RayBan-MCP\.venv\Scripts\cli-anything-rayban-mcp.exe
# macOS / Linux
claude mcp add rayban --scope user -- /path/to/RayBan-MCP/.venv/bin/cli-anything-rayban-mcp
```

**Claude Desktop** (or any MCP client using the same format), in `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "rayban": {
      "command": "C:\\path\\to\\RayBan-MCP\\.venv\\Scripts\\cli-anything-rayban-mcp.exe",
      "env": {
        "RAYBAN_BRIDGE_URL": "http://192.168.1.20:8790",
        "RAYBAN_BRIDGE_TOKEN": "YOUR_TOKEN",
        "RAYBAN_LANG": "en-US"
      }
    }
  }
}
```

The `env` block is optional if you already ran `config set`.

Then just ask: *"Look through my glasses and tell me what you see"*, *"Listen for 10 seconds and
sum it up"*, *"Say 'meeting in 5 minutes' in my glasses"*.

## Usage

### MCP tools

| Tool | Parameters | Returns |
|---|---|---|
| `glasses_status` | none | Bridge, registration, device, stream and audio state, plus problems |
| `glasses_look` | `timeout_s` (default 15) | The photo as an image, with its saved path and size |
| `glasses_snapshot` | none | Latest stream frame as an image (the stream must be running) |
| `glasses_stream` | `action` `start`/`stop`, `resolution` `low`/`medium`/`high`, `fps` 2/7/15/24/30 | Stream state |
| `glasses_listen` | `seconds` 1–60, `lang` (e.g. `en-US`), `source` `auto`/`glasses`/`bluetooth` | Transcript and saved WAV path |
| `glasses_say` | `text` (≤ 2000 chars), `lang`, `rate` 0–1 | Duration and audio route (uses the configured voice) |
| `pc_find_projects` | `query` (e.g. `jarvis`) | Project folders under `claude_dirs` whose name matches |
| `pc_new_session` | `folder` (path or project name), `prompt`, `name`, `report_back`, `allow_edits` | Opens a new Claude Code session in a visible terminal window |

The server instructs the model never to take a photo or listen unless the user asks.

### Conversation mode (hands-free)

```bash
cli-anything-rayban talk                    # starts with Claude
cli-anything-rayban talk --brain ollama     # starts with the local model
cli-anything-rayban talk --keyboard         # try it now, typing instead of talking
```

Speak after the beep; the sentence ends when you stop talking, and the answer is read in the glasses.
**Name who you want to talk to, at the start of the sentence:**

| You say | What happens |
|---|---|
| "Claude, what's the weather in Lyon?" | Claude answers, and stays active for the next sentences |
| "Ollama, tell me a joke" / "local model, …" | Your local model answers, and stays active |
| "switch to Ollama" / "passe en local" | Switches without asking anything |
| "repeat" · "new conversation" · "stop" | Repeats · forgets the current history · ends |

- After a silence the assistant goes to **standby**: it ignores everything until you say "Claude" or
  "Ollama" at the start of a sentence. `--always-name` requires the name every time.
- **Claude** runs through [Claude Code](https://claude.com/claude-code) (`claude -p`, your own
  account and usage limits, no API key). Web search is its only tool: speech picked up by the
  microphone cannot read your files or run commands.
- **Ollama** runs on your computer. Pick the model with `config set --ollama-model NAME`. The first
  load can take a minute or more from a hard drive; it then stays loaded for 30 minutes.
- Each brain has **its own history**: what you tell the local model is never passed on to Claude.
- Requires an up-to-date RayBan Bridge app; an older one records for the full `--max-seconds`.
- **Background:** recent RayBan Bridge builds keep a silent audio session running, so speaking in
  the glasses (`say`, alerts) keeps working with the app in the background or the iPhone locked.
  Listening may still need the app on screen. If a call or another app cuts the audio, the bridge
  answers `app_in_background`: reopen the app once. Older builds answered
  `internal: Session activation failed` in that case.

#### Let Claude see and use your computer (`--access pc`)

By default the Claude you talk to can only search the web. With PC access it can also look through
your glasses, read your files, run commands, and talk to your other Claude Code sessions:

```bash
cli-anything-rayban config set --claude-access pc --claude-dirs "C:\Users\me;D:\projects"
cli-anything-rayban talk                    # or once: talk --access pc
```

| You say | What happens |
|---|---|
| "Claude, what am I looking at?" / "read this sign" | Takes a photo through the glasses (only when you ask) |
| "Claude, what's in my notes file?" | Reads files in `--claude-dirs` (default: your home folder) |
| "Claude, create a file … / run …" | Says the real action (shown in full on the computer screen), **"Tu confirmes ?"**, and only acts on a spoken **yes** |
| "Claude, which Claude Code sessions are open?" | Lists the sessions running on the computer |
| "Claude, ask the Jarvis session where it's at" | Sends the message (after your yes); the session's answer is read in your glasses when it arrives |
| "Claude, start a session in the Pokz project to fix the login button" | Finds the folder, says what it will open, and after your yes opens a new Claude Code window there with your request. The session reports back to `Lunettes` when done |

How it works: a single `claude -p` process stays open during the conversation (stream-json), named
**`Lunettes`** so other sessions can message it back. Three levels:

- **free**: reading inside `--claude-dirs`, web search, a photo when you ask, listing sessions;
- **after your spoken "yes"**: commands, file changes, opening a web page, reading elsewhere, messages
  to a session. "Oui mais attends" means no. With `voice_check`, only your voice counts: if it cannot
  be verified, the action is refused;
- **refused by voice**: secret folders (`.ssh`, `.env`, `.claude`, `AppData`…) and irreversible
  commands (deleting a folder, `git push --force`, formatting…). Do those at the keyboard. This is a
  seat belt, not a vault: listen to the command before saying yes.

 Your Claude Code settings, hooks, project
`CLAUDE.md` and other MCP servers are not loaded (`--setting-sources ""`, `--strict-mcp-config`).

New sessions are ordinary Claude Code sessions: they keep your permission settings, so if one asks
for a permission you hear "La session X attend ta réponse" and answer it on the computer (say
"it may edit files without asking" to open it with `--permission-mode acceptEdits`). A folder where
Claude Code was never opened shows "Trust this folder?": the bridge never answers that for you, so
open Claude Code there once by hand first.

> ⚠️ Without `voice_check`, anyone near you can talk to your glasses and say "yes". Files in
> `--claude-dirs` can be read and spoken out loud without confirmation. Keep the folder list small,
> enroll your voice, and use the default web access when you are not alone.

### Alerts from your Claude Code sessions

```bash
cli-anything-rayban notify install      # adds hooks to ~/.claude/settings.json (other hooks are kept)
cli-anything-rayban notify say "test"   # try it
cli-anything-rayban notify uninstall
```

Your glasses then say **"La session X a fini."** when a session finishes a task that took at least
60 seconds (`config set --notify-min-seconds N`), and **"La session X attend ta réponse."** when one
needs a permission or an answer. X is the session's name as Claude Code shows it (its folder name
if it has none). During conversation mode the alert
is read between two sentences instead of talking over you. Hooks never block Claude Code: if the
glasses cannot be reached, the alert is dropped.

### CLI

```bash
cli-anything-rayban                          # interactive REPL
cli-anything-rayban status
cli-anything-rayban camera photo             # saves a JPEG, prints path and size
cli-anything-rayban camera stream start --resolution medium --fps 15
cli-anything-rayban camera snapshot
cli-anything-rayban camera stream stop
cli-anything-rayban audio listen -s 5 --lang en-US
cli-anything-rayban audio say "Hello" --lang en-US
cli-anything-rayban --json camera photo      # machine-readable output for agents
```

Global options: `--json`, `--url`, `--token`, `--timeout`. Every command has `--help`.
On error the exit code is `2`; with `--json` the error is printed as
`{"error": {"code": "...", "message": "..."}}`.

### Custom voice (a Jarvis-like assistant)

By default the iPhone's own speech synthesis talks in the glasses. You can instead have the computer
make the voice with [Piper](https://github.com/OHF-Voice/piper1-gpl) (local, offline, about 30× faster
than real time on an ordinary CPU) and the iPhone simply play it:

```bash
pip install piper-tts                                  # GPL-3.0, optional
cli-anything-rayban voice install fr_FR-tom-medium     # downloads the voice and selects it
cli-anything-rayban voice try "Tous les systèmes sont opérationnels."
cli-anything-rayban config set --voice-effect none     # plain voice instead of the deeper "AI" effect
cli-anything-rayban config set --voice iphone          # back to the iPhone voice
```

The `jarvis` effect (default) lowers the voice a little and adds a light metallic sheen and room.
Every spoken sentence uses it: conversation mode, alerts and `glasses_say`. It needs a recent
RayBan Bridge (`/v1/play`); with an older app, or if Piper fails, the iPhone voice takes over so no
alert is lost. Other voices: `voice install <name>` with any name from the
[Piper voice list](https://huggingface.co/rhasspy/piper-voices).

**Cloned voice (NVIDIA GPU).** `tools/qwen_voice_server.py` keeps
[faster-qwen3-tts](https://pypi.org/project/faster-qwen3-tts/) (Qwen3-TTS with CUDA graphs) loaded and
imitates a 5 to 15 s reference recording that you have the right to use. Install it in its own
virtual environment (it pins `transformers==5.15.1`), see the header of the script, then:

```bash
python tools/qwen_voice_server.py --ref my-voice.wav --ref-text "Exact words said in my-voice.wav." --port 8795
cli-anything-rayban config set --voice server:http://127.0.0.1:8795 --voice-effect none
```

The first sentence after start-up takes about 15 s; after that the small 0.6B model speaks faster than
real time on a GTX 1080 Ti (about 1 s before the first word). Answers are split into sentences and the
next one is generated while the current one plays. The server only listens on `127.0.0.1`.

**Voice started for you.** `config set --voice-start "<server launch command>"`: `talk` starts the
cloned voice and stops it at the end. If it cannot start (GPU full, port taken), it says why instead
of silently falling back to the iPhone voice.

**When is the microphone open?** Only during a conversation: it opens when `talk` runs and the app
is on screen, and closes at the end (3 minutes later at most). The app's "Autoriser le micro" switch
turns it off for good.

**Wake word and transcription.** With a recent app, the iPhone microphone stays open all the time
in a single audio setup (music is never cut), the word "Claude" is spotted on the iPhone, a beep
confirms it heard you, and your request is transcribed on the computer by Whisper
(`pip install faster-whisper`; NVIDIA GPU if available, otherwise CPU), which gets names and
numbers right far more often. `config set --stt iphone` keeps the iPhone transcription instead.

**Sounds.** Three rising notes: "Claude" was heard, go ahead. Two low notes: it is your voice but the
name is unclear, say "Claude" again (only with `voice_check`). Two falling notes: thinking. Run `talk`
in a normal terminal, not as administrator: otherwise your other sessions cannot answer it.

**Only your voice.** `pip install sherpa-onnx`, then `cli-anything-rayban voice enroll` (say four
sentences in the glasses): talk then ignores sentences spoken by someone else, a TV or a video.
Everything stays on the computer. `config set --voice-threshold 0.55` is stricter,
`voice forget` deletes the voiceprint. In the app, "Micro: Glasses (like Meta)" listens through the
glasses' mic, which mostly hears you (music keeps playing, in call quality); "iPhone" keeps
high-quality music.

**Music while talking.** The glasses' microphone switches Bluetooth to "call" mode, which lowers music
quality: that is a Bluetooth limit. Choose in the app: "Lunettes (comme Meta)", or "iPhone (musique
HD)" with the iPhone close to you. The computer follows that choice; `talk --sleep-mic phone` or
`glasses` (or `config set --sleep-mic …`) overrides it.

### Configuration

Precedence: command-line options › environment variables › config file › defaults.

| Setting | `config set` option | Env variable | Default |
|---|---|---|---|
| Bridge URL | `--url` | `RAYBAN_BRIDGE_URL` | none (required) |
| Token | `--token` | `RAYBAN_BRIDGE_TOKEN` | none (required) |
| Captures folder | `--captures-dir` | `RAYBAN_CAPTURES_DIR` | `~/.cli-anything-rayban/captures` |
| Speech language | `--lang` | `RAYBAN_LANG` | `fr-FR` |
| Default brain | `--brain` | `RAYBAN_BRAIN` | `claude` |
| Claude model | `--claude-model` | `RAYBAN_CLAUDE_MODEL` | `sonnet` |
| Ollama model | `--ollama-model` | `RAYBAN_OLLAMA_MODEL` | first local model installed |
| Ollama address | `--ollama-url` | `RAYBAN_OLLAMA_URL` | `http://127.0.0.1:11434` |
| What Claude can do in `talk` | `--claude-access` (`web` / `pc`) | `RAYBAN_CLAUDE_ACCESS` | `web` |
| Folders readable in `pc` mode (`;`-separated) | `--claude-dirs` | `RAYBAN_CLAUDE_DIRS` | your home folder |
| Minimum work time before "session finished" | `--notify-min-seconds` | `RAYBAN_NOTIFY_MIN_SECONDS` | `60` |
| Voice (`iphone`, `piper:<voice>` or `server:<url>`) | `--voice` | `RAYBAN_VOICE` | `iphone` |
| Effect on the computer voice (`jarvis` / `none`) | `--voice-effect` | `RAYBAN_VOICE_EFFECT` | `jarvis` |
| Microphone (`app` = the choice made in the app, `glasses`, `phone`) | `--sleep-mic` | `RAYBAN_SLEEP_MIC` | `app` |
| Config file path | | `RAYBAN_CONFIG` | `~/.cli-anything-rayban/config.json` |

`cli-anything-rayban config show` prints the effective values and where each comes from (token
masked). `config test` checks the connection.

### Use it away from home (Tailscale)

The bridge is plain HTTP on the iPhone, so the computer can reach it from anywhere through a
[Tailscale](https://tailscale.com) network (free for personal use):

1. Install Tailscale on the computer and on the iPhone, sign in with the same account, and keep the
   VPN on on the iPhone.
2. RayBan Bridge shows a **Tailscale** line (`http://100.x.y.z:8790`) under the local URL.
3. Give the computer both addresses, separated by `;`. The first one that answers is used, so it
   works at home and away without changing anything:

```bash
cli-anything-rayban config set --url "http://192.168.1.20:8790;http://100.101.102.103:8790"
```

Away from home, every sentence travels over the phone's mobile data: expect a little more latency.
Traffic inside Tailscale is encrypted. ✅ Tested with the iPhone on mobile data (about 30 ms more).

## Try it without glasses (mock bridge)

A complete fake bridge is included. It implements the whole protocol, generates images and returns
a fixed transcript.

```bash
pip install -e "rayban/agent-harness[mcp,test]"
python -m cli_anything.rayban.tests.mock_bridge --token test
# in another terminal
cli-anything-rayban --url http://127.0.0.1:8790 --token test status
cli-anything-rayban --url http://127.0.0.1:8790 --token test camera photo
```

`--no-camera` simulates a free Apple account (no camera); `--realtime` makes `listen` and `say`
take real time.

## Privacy and security

- The glasses, iPhone and computer talk over your **local network**; the project runs no server of its
  own. When you talk to Claude, your sentences, and the photos or files you ask it to look at, go to
  Anthropic. `~/.cli-anything-rayban/talk.log` keeps timings and voice scores, never your words. Speech recognition uses Apple's `SFSpeechRecognizer`, which may send audio to
  Apple depending on the language and device. Conversation mode transcribes on the iPhone itself when
  the language allows it, and neither sends nor stores the recordings. Text addressed to Claude goes
  to Anthropic.
- Every route except `GET /v1/ping` requires the **bearer token** shown in the app (tap
  « Nouveau jeton » to change it). Traffic is plain HTTP: only use it on a network you trust and
  never expose port 8790 to the internet.
- The MCP server tells the model not to take photos or record unless you ask.
- Conversation mode with `--access pc`: see the warning in
  [Let Claude see and use your computer](#let-claude-see-and-use-your-computer---access-pc).
- Respect the people around you and your local laws on recording.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `unreachable` | Same local network? App open in the foreground? Right IP (it can change: check the URL in the app)? Some routers block traffic between devices ("client / AP isolation"). |
| Developer mode will not turn on in Meta AI | Is your developer account identity-verified, and is the Meta AI app signed in with the designated test account? See [step 3](#3-meta-developer-account-and-developer-mode). |
| Sideloadly does not see the iPhone (Windows) | Replace the Microsoft Store iTunes and install *Apple Mobile Device Support*, see [step 2](#2-install-it-on-your-iphone). |
| `unauthorized` | The token changed: copy it again from the app. |
| `not_registered` | Tap « Connecter les lunettes » and approve in Meta AI. Is Meta AI developer mode on? |
| `no_device` | Glasses off, in their case, or not connected to the iPhone. |
| `camera_unavailable` | The camera link failed: Wi-Fi with `RayBanBridge.ipa` (needs a paid account), Bluetooth with `RayBanBridge-gratuit.ipa` (experimental). |
| `app_in_background` / `Session activation failed` | iOS blocked the audio: open RayBan Bridge on screen once. `status` lists it when `background_audio` is off. |
| `permission_denied` | Allow camera / microphone / speech recognition in the app or in iOS Settings. |
| Empty transcript | Set `lang` to the language you speak, and check with `status` that the audio route is the glasses. |
| App stops opening after a week | The free Apple ID signature expired: reinstall with Sideloadly. |
| iOS build fails in Actions | Download the `build-log` artifact and open an issue with the `error:` lines. |

## Project layout

| Path | Contents |
|---|---|
| `ios/` | RayBan Bridge iPhone app (Swift / SwiftUI, XcodeGen `project.yml`) |
| `rayban/agent-harness/` | `cli-anything-rayban` package: CLI, MCP server, mock bridge, tests |
| `skills/cli-anything-rayban/SKILL.md` | Skill file for agents (CLI-Anything format) |
| `docs/bridge-protocol.md` | HTTP contract between the iPhone and the computer |
| `.github/workflows/ios.yml` | Builds the IPA on a GitHub macOS runner |
| `.github/workflows/python.yml` | Runs the Python tests on Ubuntu and Windows |

## Development

```bash
pip install -e "rayban/agent-harness[mcp,test]"
cd rayban/agent-harness
python -m pytest                              # unit + end-to-end tests against the mock bridge
RAYBAN_E2E_REAL=1 python -m pytest -k real    # optional: against real glasses
```

Writing another client or bridge? Implement [`docs/bridge-protocol.md`](docs/bridge-protocol.md).
The mock (`rayban/agent-harness/cli_anything/rayban/tests/mock_bridge.py`) is a reference
implementation of the server side.

## Roadmap

- [x] First validation of the iOS app on real glasses (free Apple ID: speaker, microphone, photo)
- [ ] Validate video streaming and the paid-account Wi-Fi build on real glasses
- [ ] Tune conversation mode on real glasses (silence thresholds, latency)
- [ ] English interface for the iOS app
- [ ] Android bridge (DAT also exists for Android)
- [x] Conversation mode with Claude or a local model, chosen by voice
- [ ] Voice memos and reminders ("note that…")
- [ ] Live translation
- [x] Ask about what you see ("what is this?": photo + voice question), with `--access pc`
- [x] Spoken alerts from Claude Code sessions (task finished, waiting for you)
- [x] Voice control of the computer and of Claude Code sessions, with spoken confirmation
- [x] Open a new Claude Code session by voice, in a visible window
- [x] Custom computer-made voice (Piper, "Jarvis" effect)
- [ ] Glasses button and "Hey Meta, start…" (experimental DAT Inputs / Voice Invocations)
- [ ] QR code and barcode reading
- [ ] Short video clips
- [ ] Bridge discovery over Bonjour (no IP to type)
- [ ] HTTPS between the bridge and the computer

## Contributing

Bug reports, test results with your glasses model and pull requests are welcome: see
[CONTRIBUTING.md](CONTRIBUTING.md). The quickest way to help is a **hardware test report**: open an
issue with the *Hardware test report* template.

### Tested hardware

| Glasses | Phone | Apple account | Computer | Works | Not tested yet |
|---|---|---|---|---|---|
| Ray-Ban Meta | iPhone | Free | Windows 10 (wired to the router) | status, `say`, `listen`, photo over Bluetooth, `talk` with Claude | video stream, Wi-Fi camera, `talk --access pc` by voice (tested with `--keyboard`) |

Add your setup through a test report and it will be listed here. Code comments and messages are in French for now; English
contributions are fine.

## Credits

- [Meta Wearables Device Access Toolkit](https://github.com/meta/meta-wearables-dat-ios), used under
  its own license and pulled in as a Swift package (not redistributed here).
- [HKUDS/CLI-Anything](https://github.com/HKUDS/CLI-Anything) for the CLI conventions and the REPL skin.
- [Model Context Protocol](https://modelcontextprotocol.io) Python SDK.

## License

[MIT](LICENSE) for the code in this repository. The Meta SDK keeps its own license and terms.
