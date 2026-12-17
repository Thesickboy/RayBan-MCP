# RayBan-MCP

**Give Claude (or any AI agent) eyes, ears and a voice through your Ray-Ban Meta glasses.**

[Français](README.fr.md) · [Bridge protocol](docs/bridge-protocol.md) · [Agent skill](skills/cli-anything-rayban/SKILL.md)

Ask Claude *"what am I looking at?"*, *"listen for 10 seconds"* or *"tell me in my glasses when…"*,
and it uses the camera, microphone and speakers of your glasses.

```
 Ray-Ban Meta ──Bluetooth + Wi-Fi──▶ iPhone: "RayBan Bridge" app (Meta Wearables DAT SDK)
                                        │  small HTTP API on your local Wi-Fi
                                        ▼
 PC: cli-anything-rayban (CLI)  ──▶  MCP server "rayban"  ──▶  Claude Code / Claude Desktop / any MCP client
```

> ⚠️ **Status: early / experimental.** The PC side (CLI + MCP server) is fully tested against a
> mock bridge. The iOS app is built by GitHub Actions and is still being validated on real
> hardware. Issues and pull requests are very welcome.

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
| Health check with a list of problems to fix | `glasses_status` | `status` |

Photos (JPEG) and recordings (WAV) are also saved on your computer.

## How it works

Meta offers no cloud API for the glasses. The official way in is the
[Meta Wearables Device Access Toolkit (DAT)](https://wearables.developer.meta.com/docs/develop/dat/getting-started-toolkit/),
a **mobile** SDK. So the project has three parts:

1. **`ios/` – RayBan Bridge**: a small SwiftUI app built on DAT 1.1.0. It talks to the glasses
   (camera over the glasses' Wi-Fi, microphone and speakers over Bluetooth HFP) and exposes a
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
- A computer (Windows, macOS or Linux) with **Python 3.10+**, on the **same Wi-Fi** as the iPhone.
- A **GitHub account** to build the app with GitHub Actions (free). **No Mac needed.**
- To install the app: [Sideloadly](https://sideloadly.io) (Windows / macOS) or Xcode, and an Apple ID.

## Free vs paid Apple account

DAT streams the camera over the glasses' own Wi-Fi, which needs the iOS **Hotspot Configuration**
and **Access Wi-Fi Information** capabilities. Apple only grants them to members of the paid
[Apple Developer Program](https://developer.apple.com/programs/) (see Apple's
[capability table](https://developer.apple.com/help/account/reference/supported-capabilities-ios)).

| Feature | Free Apple ID (re-sign every 7 days) | Apple Developer Program |
|---|---|---|
| Speak in the glasses (`say`) | ✅ | ✅ |
| Microphone + transcription (`listen`) | ✅ (Bluetooth HFP) | ✅ |
| Photo / video stream (`look`, `snapshot`, `stream`) | 🧪 over Bluetooth, experimental: lower quality, not yet confirmed on real glasses | ✅ over Wi-Fi |

The SDK also has an optional **Bluetooth Classic** camera link that needs no paid capability.
`RayBanBridge-gratuit.ipa` uses it. Meta recommends Wi-Fi, and Apple would not accept the Bluetooth
link on the App Store, which does not matter for a personal install. If you try it, please open an
issue with the result.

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

### 3. Turn on developer mode in the Meta AI app

DAT is a developer preview: third-party apps can only connect when developer mode is on.

1. Open **Meta AI** › *Settings* › *App info*.
2. Tap the **version number 5 times**.
3. Turn on **Developer mode**.

Keep the glasses firmware and the Meta AI app up to date.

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
| `glasses_say` | `text` (≤ 2000 chars), `lang`, `rate` 0–1 | Duration and audio route |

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
| Config file path | | `RAYBAN_CONFIG` | `~/.cli-anything-rayban/config.json` |

`cli-anything-rayban config show` prints the effective values and where each comes from (token
masked). `config test` checks the connection.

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

- Everything stays on your **local network**: glasses → iPhone → your computer. The project runs no
  server of its own. Speech recognition uses Apple's `SFSpeechRecognizer`, which may send audio to
  Apple depending on the language and device. Conversation mode transcribes on the iPhone itself when
  the language allows it, and neither sends nor stores the recordings. Text addressed to Claude goes
  to Anthropic.
- Every route except `GET /v1/ping` requires the **bearer token** shown in the app (tap
  « Nouveau jeton » to change it). Traffic is plain HTTP: only use it on a network you trust and
  never expose port 8790 to the internet.
- The MCP server tells the model not to take photos or record unless you ask.
- Respect the people around you and your local laws on recording.

## Troubleshooting

| Symptom | What to check |
|---|---|
| `unreachable` | Same Wi-Fi? App open in the foreground? Right IP? Some routers block traffic between devices ("client / AP isolation"). |
| `unauthorized` | The token changed: copy it again from the app. |
| `not_registered` | Tap « Connecter les lunettes » and approve in Meta AI. Is Meta AI developer mode on? |
| `no_device` | Glasses off, in their case, or not connected to the iPhone. |
| `camera_unavailable` | The camera link failed: Wi-Fi with `RayBanBridge.ipa` (needs a paid account), Bluetooth with `RayBanBridge-gratuit.ipa` (experimental). |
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

- [ ] First validation of the iOS app on real glasses
- [ ] English interface for the iOS app
- [ ] Android bridge (DAT also exists for Android)
- [x] Conversation mode with Claude or a local model, chosen by voice
- [ ] Voice memos and reminders ("note that…")
- [ ] Live translation
- [ ] Ask about what you see ("what is this?": photo + voice question)
- [ ] Spoken notifications from the computer (task finished, message received)
- [ ] Glasses button and "Hey Meta, start…" (experimental DAT Inputs / Voice Invocations)
- [ ] QR code and barcode reading
- [ ] Short video clips
- [ ] Bridge discovery over Bonjour (no IP to type)
- [ ] HTTPS between the bridge and the computer

## Contributing

Bug reports, test results with your glasses model and pull requests are welcome: see
[CONTRIBUTING.md](CONTRIBUTING.md). Code comments and messages are in French for now; English
contributions are fine.

## Credits

- [Meta Wearables Device Access Toolkit](https://github.com/meta/meta-wearables-dat-ios), used under
  its own license and pulled in as a Swift package (not redistributed here).
- [HKUDS/CLI-Anything](https://github.com/HKUDS/CLI-Anything) for the CLI conventions and the REPL skin.
- [Model Context Protocol](https://modelcontextprotocol.io) Python SDK.

## License

[MIT](LICENSE) for the code in this repository. The Meta SDK keeps its own license and terms.
