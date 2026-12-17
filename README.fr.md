# RayBan-MCP

**Donne des yeux, des oreilles et une voix à Claude (ou à n'importe quel agent IA) grâce à tes lunettes Ray-Ban Meta.**

[English](README.md) · [Protocole du pont](docs/bridge-protocol.md) · [Skill pour agents](skills/cli-anything-rayban/SKILL.md)

Demande à Claude *« qu'est-ce que je regarde ? »*, *« écoute 10 secondes »* ou *« dis-moi dans
les lunettes quand… »* : il utilise la caméra, le micro et les haut-parleurs de tes lunettes.

```
 Ray-Ban Meta ──Bluetooth + WiFi──▶ iPhone : app « RayBan Bridge » (SDK Meta Wearables DAT)
                                       │  petite API HTTP sur ton WiFi local
                                       ▼
 PC : cli-anything-rayban (CLI)  ──▶  serveur MCP « rayban »  ──▶  Claude Code / Claude Desktop / tout client MCP
```

> ⚠️ **État : jeune et expérimental.** Le côté PC (CLI + serveur MCP) est entièrement testé contre
> un faux pont. L'app iOS est compilée par GitHub Actions et encore en validation sur de vraies
> lunettes. Les tickets et pull requests sont les bienvenus.

> Projet indépendant, sans lien avec Meta Platforms ni Ray-Ban / EssilorLuxottica.
> « Ray-Ban » et « Meta » sont des marques de leurs propriétaires respectifs.

---

## Fonctions

| Fonction | Outil MCP | CLI |
|---|---|---|
| Prendre une photo avec la caméra des lunettes (renvoyée au modèle comme image) | `glasses_look` | `camera photo` |
| Démarrer / arrêter le flux vidéo | `glasses_stream` | `camera stream start\|stop` |
| Récupérer la dernière image du flux (rapide) | `glasses_snapshot` | `camera snapshot` |
| Écouter le micro des lunettes + transcription (faite sur l'iPhone) | `glasses_listen` | `audio listen` |
| Faire parler les lunettes (synthèse vocale) | `glasses_say` | `audio say` |
| **Discuter mains libres** avec Claude ou un modèle local Ollama, choisi à la voix | | `talk` |
| Diagnostic avec la liste des problèmes à corriger | `glasses_status` | `status` |

Les photos (JPEG) et enregistrements (WAV) sont aussi rangés sur ton ordinateur.

## Principe

Meta ne propose pas d'API cloud pour les lunettes. La seule voie officielle est le
[Meta Wearables Device Access Toolkit (DAT)](https://wearables.developer.meta.com/docs/develop/dat/getting-started-toolkit/),
un SDK **mobile**. Le projet a donc trois morceaux :

1. **`ios/` – RayBan Bridge** : une petite app SwiftUI basée sur DAT 1.1.0. Elle parle aux lunettes
   (caméra via le WiFi des lunettes, micro et haut-parleurs via le Bluetooth HFP) et ouvre une API
   HTTP protégée par jeton sur le port `8790` de ton réseau local. Le contrat est dans
   [`docs/bridge-protocol.md`](docs/bridge-protocol.md).
2. **`rayban/agent-harness/` – `cli-anything-rayban`** : une CLI Python au format
   [CLI-Anything](https://github.com/HKUDS/CLI-Anything) (`--json` partout, mode interactif,
   `SKILL.md`). Tout agent capable de lancer une commande peut piloter les lunettes.
3. **`cli-anything-rayban-mcp`** : un serveur MCP (stdio) sur le même cœur, pour Claude Code,
   Claude Desktop ou tout autre client MCP.

Comme le pont parle HTTP, tu peux aussi l'appeler depuis tes scripts, Home Assistant, n8n, etc.

## Prérequis

- Des Ray-Ban Meta compatibles avec le Meta Wearables Device Access Toolkit, à jour et appairées à
  l'app **Meta AI**.
- Un **iPhone** sous iOS 17.2 ou plus. Android n'est pas encore géré.
- Un ordinateur (Windows, macOS ou Linux) avec **Python 3.10+**, sur le **même WiFi** que l'iPhone.
- Un **compte GitHub** pour compiler l'app avec GitHub Actions (gratuit). **Pas besoin de Mac.**
- Pour installer l'app : [Sideloadly](https://sideloadly.io) (Windows / macOS) ou Xcode, et un Apple ID.

## Compte Apple gratuit ou payant

DAT fait passer la caméra par le WiFi des lunettes, ce qui exige les capacités iOS **Hotspot
Configuration** et **Access Wi-Fi Information**. Apple ne les donne qu'aux membres de
l'[Apple Developer Program](https://developer.apple.com/programs/) payant (voir le
[tableau des capacités](https://developer.apple.com/help/account/reference/supported-capabilities-ios)).

| Fonction | Apple ID gratuit (à resigner tous les 7 jours) | Apple Developer Program |
|---|---|---|
| Parler dans les lunettes (`say`) | ✅ | ✅ |
| Micro + transcription (`listen`) | ✅ (Bluetooth HFP) | ✅ |
| Photo / flux vidéo (`look`, `snapshot`, `stream`) | 🧪 par Bluetooth, expérimental : qualité réduite, pas encore confirmé sur de vraies lunettes | ✅ par WiFi |

Le SDK garde aussi une liaison caméra facultative en **Bluetooth classique**, sans capacité payante.
`RayBanBridge-gratuit.ipa` l'utilise. Meta recommande le WiFi, et Apple la refuserait sur l'App Store,
ce qui ne gêne pas une installation personnelle. Si tu l'essaies, ouvre un ticket avec le résultat.

## Mise en route

### 1. Compiler l'app iPhone (sans Mac)

1. **Forke** ce dépôt.
2. Dans ton fork, ouvre l'onglet **Actions** et active les workflows si GitHub le demande.
3. Lance **« iOS — compiler l'app RayBan Bridge »** (*Run workflow*). Il tourne aussi à chaque push
   qui touche `ios/`.
4. Quand c'est vert, télécharge l'artefact **`RayBanBridge-ipa`** et dézippe-le. Il contient deux fichiers :
   - `RayBanBridge-gratuit.ipa` pour un **Apple ID gratuit** (audio, caméra Bluetooth expérimentale) ;
   - `RayBanBridge.ipa` pour un **compte Apple Developer payant** (caméra en WiFi).

> Tu as un Mac ? `brew install xcodegen && cd ios && xcodegen generate`, ouvre
> `RayBanBridge.xcodeproj`, choisis ton équipe et lance l'app sur ton iPhone.

### 2. Installer sur l'iPhone

Avec **Sideloadly** (Windows ou macOS) :

1. Installe Sideloadly. Sous Windows, installe aussi iTunes et iCloud **depuis le site d'Apple**
   (pas les versions du Microsoft Store).
2. Branche l'iPhone en USB et fais confiance à l'ordinateur.
3. Glisse la bonne IPA (`RayBanBridge-gratuit.ipa` avec un Apple ID gratuit) dans Sideloadly, entre ton Apple ID, clique **Start**.
4. Sur l'iPhone : *Réglages › Général › VPN et gestion de l'appareil*, puis fais confiance à ton Apple ID.
5. Si iOS le demande, active *Réglages › Confidentialité et sécurité › Mode développeur* et redémarre.

Avec un Apple ID gratuit, l'app expire au bout de **7 jours** : refais l'étape 3 (tes réglages sont gardés).

### 3. Activer le mode développeur dans Meta AI

1. Ouvre **Meta AI** › *Réglages* › *Infos de l'app*.
2. Tape **5 fois sur le numéro de version**.
3. Active **Mode développeur**.

Garde le firmware des lunettes et l'app Meta AI à jour.

### 4. Appairer les lunettes dans RayBan Bridge

1. Touche **« Connecter les lunettes »**. Meta AI s'ouvre : accepte, tu reviens dans l'app.
2. Touche **« Autoriser la caméra des lunettes »** et
   **« Autoriser micro + reconnaissance vocale »**.
3. Note l'**URL** (`http://<ip-iphone>:8790`) et le **jeton** affichés.
   **« Copier la commande de configuration »** copie la commande toute prête.
4. Vérifie avec **« Dire « Le pont fonctionne » »**.
5. **Laisse l'app ouverte au premier plan** (elle empêche l'écran de se mettre en veille).

### 5. Installer la CLI et le serveur MCP sur l'ordinateur

```bash
git clone https://github.com/Thesickboy/RayBan-MCP.git
cd RayBan-MCP
python -m venv .venv
# Windows : .venv\Scripts\activate      macOS / Linux : source .venv/bin/activate
pip install -e "rayban/agent-harness[mcp]"

cli-anything-rayban config set --url http://192.168.1.20:8790 --token TON_JETON
cli-anything-rayban status
cli-anything-rayban audio say "Bonjour depuis mon PC"
```

`status` dit exactement ce qui manque (pont injoignable, lunettes non enregistrées ou non
connectées, permission caméra…).

### 6. Brancher sur Claude

**Claude Code**

```bash
# Windows (adapte le chemin à ton clone)
claude mcp add rayban --scope user -- C:\chemin\vers\RayBan-MCP\.venv\Scripts\cli-anything-rayban-mcp.exe
# macOS / Linux
claude mcp add rayban --scope user -- /chemin/vers/RayBan-MCP/.venv/bin/cli-anything-rayban-mcp
```

**Claude Desktop** (ou tout client MCP au même format), dans `claude_desktop_config.json` :

```json
{
  "mcpServers": {
    "rayban": {
      "command": "C:\\chemin\\vers\\RayBan-MCP\\.venv\\Scripts\\cli-anything-rayban-mcp.exe",
      "env": {
        "RAYBAN_BRIDGE_URL": "http://192.168.1.20:8790",
        "RAYBAN_BRIDGE_TOKEN": "TON_JETON"
      }
    }
  }
}
```

Le bloc `env` est facultatif si tu as déjà fait `config set`.

Ensuite, demande simplement : *« Regarde à travers mes lunettes et dis-moi ce que tu vois »*,
*« Écoute 10 secondes et résume »*, *« Dis "réunion dans 5 minutes" dans mes lunettes »*.

## Utilisation

Les tableaux complets des outils MCP, des commandes CLI et des réglages sont dans le
[README anglais](README.md#usage). L'essentiel :

```bash
cli-anything-rayban                          # mode interactif
cli-anything-rayban camera photo             # photo → JPEG enregistré
cli-anything-rayban audio listen -s 5        # 5 s de micro + transcription
cli-anything-rayban audio say "Bonjour"
cli-anything-rayban --json camera photo      # sortie JSON pour les agents
cli-anything-rayban config show              # réglages effectifs et leur origine
```

Variables d'environnement : `RAYBAN_BRIDGE_URL`, `RAYBAN_BRIDGE_TOKEN`, `RAYBAN_CAPTURES_DIR`,
`RAYBAN_LANG` (défaut `fr-FR`), `RAYBAN_CONFIG`.

### Mode conversation (mains libres)

```bash
cli-anything-rayban talk                    # démarre avec Claude
cli-anything-rayban talk --brain ollama     # démarre avec le modèle local
cli-anything-rayban talk --keyboard         # à essayer tout de suite, en tapant au lieu de parler
```

Parle après le bip : la phrase se termine quand tu te tais, et la réponse est lue dans les lunettes.
**Nomme à qui tu parles, en début de phrase :**

| Tu dis | Ce qui se passe |
|---|---|
| « Claude, quel temps fait-il à Lyon ? » | Claude répond, et reste actif pour la suite |
| « Ollama, raconte une blague » / « modèle local, … » | Ton modèle local répond, et reste actif |
| « Passe sur Ollama » / « passe en local » | Change sans poser de question |
| « Répète » · « nouvelle conversation » · « stop » | Répète · oublie l'historique en cours · termine |

- Après un silence, l'assistant passe **en veille** : il ignore tout jusqu'à une phrase qui commence
  par « Claude » ou « Ollama ». `--always-name` exige le nom à chaque fois.
- **Claude** passe par [Claude Code](https://claude.com/claude-code) (`claude -p`, ton compte et tes
  limites d'utilisation, sans clé API). Son seul outil est la recherche web : une phrase captée par le
  micro ne peut ni lire tes fichiers ni lancer de commande.
- **Ollama** tourne sur ton ordinateur. Choisis le modèle avec `config set --ollama-model NOM`. Le
  premier chargement peut prendre une minute ou plus depuis un disque dur ; le modèle reste ensuite
  chargé 30 minutes.
- Chaque cerveau a **son propre historique** : ce que tu dis au modèle local n'est jamais transmis à Claude.
- Il faut une app RayBan Bridge à jour : une ancienne enregistre pendant toute la durée `--max-seconds`.

## Essayer sans lunettes (faux pont)

```bash
pip install -e "rayban/agent-harness[mcp,test]"
python -m cli_anything.rayban.tests.mock_bridge --token test
# dans un autre terminal
cli-anything-rayban --url http://127.0.0.1:8790 --token test camera photo
```

`--no-camera` simule un compte Apple gratuit ; `--realtime` fait durer `listen` et `say` en vrai.

## Vie privée et sécurité

- Tout reste sur ton **réseau local** : lunettes → iPhone → ton ordinateur. Le projet n'a aucun
  serveur. La transcription utilise `SFSpeechRecognizer` d'Apple, qui peut envoyer l'audio à Apple
  selon la langue et l'appareil. Le mode conversation transcrit sur l'iPhone quand la langue le
  permet, et ne transmet ni ne garde les enregistrements. Le texte adressé à Claude va chez Anthropic.
- Toutes les routes sauf `GET /v1/ping` exigent le **jeton** affiché dans l'app (« Nouveau jeton »
  pour le changer). Le trafic est en HTTP simple : uniquement sur un réseau de confiance, n'expose
  jamais le port 8790 sur Internet.
- Le serveur MCP interdit au modèle de prendre une photo ou d'écouter sans que tu le demandes.
- Respecte les personnes autour de toi et la loi sur les enregistrements.

## Dépannage

| Symptôme | À vérifier |
|---|---|
| `unreachable` | Même WiFi ? App ouverte au premier plan ? Bonne IP ? Certaines box isolent les appareils entre eux. |
| `unauthorized` | Le jeton a changé : recopie-le depuis l'app. |
| `not_registered` | « Connecter les lunettes » puis accepter dans Meta AI. Mode développeur Meta AI activé ? |
| `no_device` | Lunettes éteintes, dans l'étui, ou pas connectées à l'iPhone. |
| `camera_unavailable` | La liaison caméra a échoué : WiFi avec `RayBanBridge.ipa` (compte payant requis), Bluetooth avec `RayBanBridge-gratuit.ipa` (expérimental). |
| `permission_denied` | Autorise caméra / micro / reconnaissance vocale dans l'app ou les Réglages iOS. |
| Transcription vide | Règle `lang` sur ta langue ; vérifie avec `status` que la sortie audio est bien les lunettes. |
| L'app ne s'ouvre plus après une semaine | Signature Apple ID gratuite expirée : réinstalle avec Sideloadly. |
| La compilation iOS échoue dans Actions | Télécharge l'artefact `build-log` et ouvre un ticket avec les lignes `error:`. |

## Contribuer

Voir [CONTRIBUTING.md](CONTRIBUTING.md). Retours de test avec ton modèle de lunettes bienvenus !

## Licence

[MIT](LICENSE) pour le code de ce dépôt. Le SDK Meta garde sa propre licence et ses conditions.
`utils/repl_skin.py` vient de CLI-Anything (Apache 2.0).
