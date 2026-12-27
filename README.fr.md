# RayBan-MCP

**Donne des yeux, des oreilles et une voix à Claude (ou à n'importe quel agent IA) grâce à tes lunettes Ray-Ban Meta.**

[English](README.md) · [Protocole du pont](docs/bridge-protocol.md) · [Skill pour agents](skills/cli-anything-rayban/SKILL.md)

Demande à Claude *« qu'est-ce que je regarde ? »*, *« écoute 10 secondes »* ou *« dis-moi dans
les lunettes quand… »* : il utilise la caméra, le micro et les haut-parleurs de tes lunettes.

```
 Ray-Ban Meta ──Bluetooth (ou WiFi)──▶ iPhone : app « RayBan Bridge » (SDK Meta Wearables DAT)
                                          │  petite API HTTP sur ton réseau local
                                          ▼
 PC : cli-anything-rayban (CLI)  ──▶  serveur MCP « rayban »  ──▶  Claude Code / Claude Desktop / tout client MCP
```

> ✅ **État : jeune, mais ça marche sur de vraies lunettes.** Testé en décembre 2026 sur des Ray-Ban
> Meta avec un iPhone, un **Apple ID gratuit** et un PC Windows : état, haut-parleur, micro avec
> transcription et **photos (1440×1080 par Bluetooth)** fonctionnent. Le flux vidéo et la version
> WiFi du compte payant n'ont pas encore été testés sur matériel. Retours de test, tickets et pull
> requests bienvenus (voir [Contribuer](#contribuer)).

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
| Faire parler les lunettes (voix de l'iPhone, ou voix « Jarvis » fabriquée sur le PC) | `glasses_say` | `audio say`, `voice` |
| Ouvrir une nouvelle session Claude Code dans une fenêtre visible | `pc_new_session` | à la voix dans `talk --access pc` |
| **Discuter mains libres** avec Claude ou un modèle local Ollama, choisi à la voix | | `talk` |
| …et laisser Claude voir, utiliser ton ordinateur (confirmation à voix haute) et parler à tes sessions Claude Code | | `talk --access pc` |
| Entendre dans les lunettes qu'une session Claude Code a fini ou t'attend | | `notify install` |
| Diagnostic avec la liste des problèmes à corriger | `glasses_status` | `status` |

Les photos (JPEG) et enregistrements (WAV) sont aussi rangés sur ton ordinateur.

## Principe

Meta ne propose pas d'API cloud pour les lunettes. La seule voie officielle est le
[Meta Wearables Device Access Toolkit (DAT)](https://wearables.developer.meta.com/docs/develop/dat/getting-started-toolkit/),
un SDK **mobile**. Le projet a donc trois morceaux :

1. **`ios/` – RayBan Bridge** : une petite app SwiftUI basée sur DAT 1.1.0. Elle parle aux lunettes
   (caméra par Bluetooth ou par le WiFi des lunettes, micro et haut-parleurs via le Bluetooth HFP) et ouvre une API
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
- Un ordinateur (Windows, macOS ou Linux) avec **Python 3.10+**, sur le **même réseau local** que
  l'iPhone. Un PC branché à la box par câble convient : il n'a pas besoin de WiFi.
- Un **compte GitHub** pour compiler l'app avec GitHub Actions (gratuit). **Pas besoin de Mac.**
- Pour installer l'app : [Sideloadly](https://sideloadly.io) (Windows / macOS) ou Xcode, et un Apple ID
  (un gratuit suffit).
- Un **compte développeur Meta vérifié** (gratuit), exigé par Meta depuis le 9 décembre 2026 pour
  activer le mode développeur, voir l'[étape 3](#3-compte-développeur-meta-et-mode-développeur). Il faut avoir 18 ans.

## Compte Apple gratuit ou payant

**Un Apple ID gratuit suffit pour tout ce qui a été testé, caméra comprise.**

| Fonction | Apple ID gratuit (à resigner tous les 7 jours) | Apple Developer Program |
|---|---|---|
| Parler dans les lunettes (`say`) | ✅ testé | ✅ |
| Micro + transcription (`listen`) | ✅ testé (Bluetooth HFP) | ✅ |
| Photo (`look`) | ✅ testé par Bluetooth (1440×1080) | ✅ par WiFi (pas encore testé) |
| Flux vidéo (`stream`, `snapshot`) | 🧪 par Bluetooth, pas encore testé | ✅ par WiFi (pas encore testé) |

Par défaut, DAT fait passer la caméra par le WiFi des lunettes, ce qui exige les capacités iOS
**Hotspot Configuration** et **Access Wi-Fi Information**. Apple ne les donne qu'aux membres de
l'[Apple Developer Program](https://developer.apple.com/programs/) payant (voir le
[tableau des capacités](https://developer.apple.com/help/account/reference/supported-capabilities-ios)).
Le SDK garde aussi une liaison caméra facultative en **Bluetooth classique**, sans capacité payante :
`RayBanBridge-gratuit.ipa` l'utilise. Meta recommande le WiFi pour la qualité, et Apple refuserait la
liaison Bluetooth sur l'App Store, ce qui ne gêne pas une installation personnelle.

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

> **Windows : Sideloadly ne voit pas l'iPhone ?** C'est le cas avec l'iTunes du Microsoft Store.
> Désinstalle-le, installe iTunes depuis le site d'Apple, puis vérifie qu'*Apple Mobile Device Support*
> est installé (*Paramètres › Applications*). S'il manque, extrais-le de l'installateur d'Apple :
> `iTunes64Setup.exe /extract` (lancé dans un dossier vide), puis ouvre `AppleMobileDeviceSupport64.msi`.
> Débranche et rebranche l'iPhone, puis relance Sideloadly.

### 3. Compte développeur Meta et mode développeur

DAT est en préversion pour développeurs : une app tierce ne se connecte que si le mode développeur
est activé dans Meta AI. **Depuis le 9 décembre 2026, Meta ne l'autorise qu'une fois ton compte
développeur vérifié et relié au compte Meta de ton téléphone.** C'est gratuit, à faire une seule
fois, compte environ 15 minutes ([guide de Meta](https://wearables.developer.meta.com/docs/develop/verification/)).

1. **Crée un compte développeur** sur la [page d'inscription](https://wearables.developer.meta.com/signup/landing/).
   Tu passes par `work.meta.com` pour créer un *Managed Meta Account* (différent de ton compte
   Facebook / Instagram), puis tu crées une **organisation** : un particulier peut le faire, mets ton nom.
2. **Vérifie ton identité** : dans le [Developer Center](https://wearables.developer.meta.com/devcenter/),
   *Team › Verification › Verify my identity* (vérification individuelle, faite par Persona). Il faut
   une pièce d'identité avec photo et un selfie en direct ; le nom du compte doit être exactement
   celui de la pièce. La réponse arrive en général en quelques minutes.
3. **Désigne ton compte de test** : *Team › Members*, **Connect** sur ta ligne, entre l'e-mail du
   **compte Meta connecté dans l'app Meta AI de ton iPhone**, **Get link**, puis ouvre le lien en
   étant connecté à ce compte et accepte.
4. Facultatif : *New project* (un nom et une description). Le mode développeur n'utilise pas les
   réglages du projet (identifiant d'app, lien universel), ils ne servent qu'à publier une app.
5. **Sur l'iPhone** : ouvre **Meta AI** › *Réglages* › *Infos de l'app*, tape **5 fois sur le numéro
   de version**, puis active **Mode développeur**. L'app vérifie maintenant ton statut avant de l'activer.

Garde le firmware des lunettes et l'app Meta AI à jour (Meta indique au minimum Meta AI V302 et
lunettes V130 pour la dernière version du kit).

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
`RAYBAN_LANG` (défaut `fr-FR`), `RAYBAN_CLAUDE_ACCESS` (`web` ou `pc`), `RAYBAN_CLAUDE_DIRS`,
`RAYBAN_NOTIFY_MIN_SECONDS`, `RAYBAN_VOICE`, `RAYBAN_VOICE_EFFECT`, `RAYBAN_SLEEP_MIC`, `RAYBAN_CONFIG`.

### Voix personnalisée (façon Jarvis)

Par défaut, c'est la synthèse vocale de l'iPhone qui parle. Tu peux faire fabriquer la voix par
l'ordinateur avec [Piper](https://github.com/OHF-Voice/piper1-gpl) (local, hors ligne, environ 30 fois
plus rapide que le temps réel sur un processeur ordinaire) ; l'iPhone se contente de la jouer :

```bash
pip install piper-tts                                  # GPL-3.0, facultatif
cli-anything-rayban voice install fr_FR-tom-medium     # télécharge la voix et la choisit
cli-anything-rayban voice try "Tous les systèmes sont opérationnels."
cli-anything-rayban config set --voice-effect none     # voix nature, sans l'effet « IA »
cli-anything-rayban config set --voice iphone          # retour à la voix de l'iPhone
```

L'effet `jarvis` (par défaut) rend la voix un peu plus grave, avec un léger reflet métallique et un
peu de pièce. Toutes les phrases l'utilisent : conversation, alertes, `glasses_say`. Il faut une
version récente de RayBan Bridge (`/v1/play`) ; avec une ancienne app, ou si Piper échoue, la voix
de l'iPhone prend le relais pour qu'aucune alerte ne se perde.

**Voix clonée (carte graphique NVIDIA).** `tools/qwen_voice_server.py` garde
[faster-qwen3-tts](https://pypi.org/project/faster-qwen3-tts/) (Qwen3-TTS accéléré) en mémoire et imite
un enregistrement de référence de 5 à 15 s que tu as le droit d'utiliser. À installer dans un
environnement Python à part (il impose `transformers==5.15.1`), voir l'en-tête du script, puis :

```bash
python tools/qwen_voice_server.py --ref ma-voix.wav --ref-text "Texte exact dit dans ma-voix.wav." --port 8795
cli-anything-rayban config set --voice server:http://127.0.0.1:8795 --voice-effect none
```

La première phrase après le démarrage prend environ 15 s ; ensuite le petit modèle 0.6B parle plus
vite que le temps réel sur une GTX 1080 Ti (environ 1 s avant le premier mot). Les réponses sont
découpées en phrases : la suivante se calcule pendant que la précédente est jouée. Le serveur
n'écoute que sur `127.0.0.1`.

**Voix lancée toute seule.** `config set --voice-start "<commande de lancement du serveur>"` : `talk`
lance la voix clonée au début et l'arrête à la fin. Si elle ne peut pas démarrer (carte graphique
pleine, port déjà pris), la raison s'affiche au lieu d'un repli silencieux sur la voix de l'iPhone.

**Quand le micro est-il ouvert ?** Seulement pendant une conversation : il s'ouvre quand `talk`
tourne et que l'app est à l'écran, et se ferme à la fin (3 minutes après au plus). L'interrupteur
« Autoriser le micro » de l'app le coupe pour de bon.

**Mot de réveil et transcription.** Avec une app récente, le micro de l'iPhone reste ouvert en
permanence dans une seule configuration audio (la musique n'est jamais coupée), le mot « Claude »
est reconnu sur l'iPhone, un bip confirme qu'il t'a entendu, et ta demande est transcrite sur le
PC par Whisper (`pip install faster-whisper` ; carte NVIDIA si elle est là, sinon processeur), bien
plus fiable pour les noms et les nombres. `config set --stt iphone` garde la transcription de
l'iPhone.

**Les petits sons.** Trois notes montantes : « Claude » entendu, parle. Deux notes graves : c'est ta
voix, mais le nom n'est pas sûr, redis « Claude » (seulement avec `voice_check`). Deux notes
descendantes : il réfléchit. Lance `talk` dans un terminal normal, pas en administrateur : sinon tes
autres sessions ne peuvent pas lui répondre.

**Seulement ta voix.** `pip install sherpa-onnx`, puis `cli-anything-rayban voice enroll` (dis
quatre phrases dans les lunettes) : talk ignore ensuite les phrases dites par quelqu'un d'autre, une
télé ou une vidéo. Tout reste sur le PC. `config set --voice-threshold 0.55` est plus strict,
`voice forget` efface l'empreinte. Dans l'app, « Micro : Lunettes (comme Meta) » écoute par le micro
des lunettes, qui entend surtout toi (la musique continue, en qualité « appel ») ; « iPhone » garde
la musique en haute qualité.

**Musique pendant la conversation.** Le micro des lunettes fait passer le Bluetooth en mode
« appel » : la musique perd en qualité, c'est une limite du Bluetooth. Choisis dans l'app :
« Lunettes (comme Meta) », ou « iPhone (musique HD) » en gardant l'iPhone près de toi. Le PC respecte
ce choix ; `talk --sleep-mic phone` ou `glasses` (ou `config set --sleep-mic …`) l'impose.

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
- **Arrière-plan :** les versions récentes de RayBan Bridge gardent une session audio silencieuse,
  donc parler dans les lunettes (`say`, alertes) marche app en arrière-plan ou iPhone verrouillé.
  L'écoute peut encore demander l'app à l'écran. Si un appel ou une autre app coupe le son, le pont
  répond `app_in_background` : rouvre l'app une fois. Les anciennes versions répondaient
  `internal: Session activation failed` dans ce cas.

#### Laisser Claude voir et utiliser ton ordinateur (`--access pc`)

Par défaut, le Claude à qui tu parles ne peut que chercher sur le web. Avec l'accès au PC, il peut
aussi regarder par tes lunettes, lire tes fichiers, lancer des commandes et parler à tes autres
sessions Claude Code :

```bash
cli-anything-rayban config set --claude-access pc --claude-dirs "C:\Users\moi;D:\projets"
cli-anything-rayban talk                    # ou une seule fois : talk --access pc
```

| Tu dis | Ce qui se passe |
|---|---|
| « Claude, qu'est-ce que je regarde ? » / « lis ce panneau » | Il prend une photo avec les lunettes (seulement si tu le demandes) |
| « Claude, qu'y a-t-il dans mon fichier de notes ? » | Il lit les fichiers de `--claude-dirs` (par défaut : ton dossier perso) |
| « Claude, crée un fichier… / lance… » | Il annonce la vraie action (affichée en entier sur l'écran du PC), **« Tu confirmes ? »**, et n'agit qu'après un **oui** à voix haute |
| « Claude, quelles sessions Claude Code sont ouvertes ? » | Il liste les sessions ouvertes sur l'ordinateur |
| « Claude, demande à la session Jarvis où elle en est » | Il envoie le message (après ton oui) ; la réponse de la session est lue dans les lunettes dès qu'elle arrive |
| « Claude, crée une session dans le projet Pokz pour corriger le bouton de connexion » | Il trouve le dossier, annonce ce qu'il va ouvrir et, après ton oui, ouvre une nouvelle fenêtre Claude Code avec ta demande. La session prévient `Lunettes` quand elle a fini |

Fonctionnement : un seul processus `claude -p` reste ouvert pendant la conversation (stream-json),
nommé **`Lunettes`** pour que les autres sessions puissent lui répondre. Trois niveaux :

- **libre** : lire dans `--claude-dirs`, chercher sur le web, prendre une photo quand tu le demandes,
  lister les sessions ;
- **après ton « oui »** : commande, fichier modifié, page web ouverte, lecture ailleurs, message à une
  session. « Oui mais attends » vaut non. Avec `voice_check`, seule ta voix compte : si elle ne peut
  pas être vérifiée, l'action est refusée ;
- **refusé à la voix** : dossiers de secrets (`.ssh`, `.env`, `.claude`, `AppData`…) et commandes
  irréversibles (effacer un dossier, `git push --force`, formater…). Fais-les au clavier. C'est une
  ceinture de sécurité, pas un coffre-fort : écoute la commande annoncée avant de dire oui.
 Tes réglages Claude Code, hooks, `CLAUDE.md` de projet et autres serveurs MCP ne sont pas
chargés (`--setting-sources ""`, `--strict-mcp-config`).

Les nouvelles sessions sont des sessions Claude Code normales : elles gardent tes réglages de
permissions. Si l'une demande une autorisation, tu entends « La session X attend ta réponse » et tu
réponds sur l'ordinateur (dis « elle peut modifier sans demander » pour l'ouvrir en
`--permission-mode acceptEdits`). Dans un dossier où Claude Code n'a jamais été ouvert, il demande
« Trust this folder? » : le pont n'y répond jamais à ta place, ouvre donc Claude Code une première
fois à la main dans ce dossier.

> ⚠️ Sans `voice_check`, n'importe qui près de toi peut parler à tes lunettes et dire « oui ». Les
> fichiers de `--claude-dirs` peuvent être lus et dits à voix haute sans confirmation. Garde peu de
> dossiers, enregistre ta voix, et reste sur l'accès web quand tu n'es pas seul.

### Alertes de tes sessions Claude Code

```bash
cli-anything-rayban notify install      # ajoute des hooks dans ~/.claude/settings.json (les autres restent)
cli-anything-rayban notify say "test"   # pour essayer
cli-anything-rayban notify uninstall
```

Tes lunettes disent alors **« La session X a fini. »** quand une session termine un travail d'au
moins 60 secondes (`config set --notify-min-seconds N`), et **« La session X attend ta réponse. »**
quand elle a besoin d'une autorisation ou d'une réponse. X est le nom de la session tel que Claude
Code l'affiche (à défaut, le nom de son dossier).
Pendant le mode conversation, l'alerte est lue entre deux phrases au lieu de te couper la parole.
Les hooks ne bloquent jamais Claude Code : si les lunettes sont injoignables, l'alerte est perdue.

### Hors de la maison (Tailscale)

Le pont est un simple serveur HTTP sur l'iPhone : l'ordinateur peut donc le joindre de partout via
un réseau [Tailscale](https://tailscale.com) (gratuit pour un usage perso) :

1. Installe Tailscale sur l'ordinateur et sur l'iPhone, connecte-les au même compte, et laisse le
   VPN activé sur l'iPhone.
2. RayBan Bridge affiche une ligne **Tailscale** (`http://100.x.y.z:8790`) sous l'URL locale.
3. Donne les deux adresses à l'ordinateur, séparées par `;`. La première qui répond est utilisée :
   ça marche à la maison comme dehors, sans rien changer :

```bash
cli-anything-rayban config set --url "http://192.168.1.20:8790;http://100.101.102.103:8790"
```

Dehors, chaque phrase passe par les données mobiles du téléphone : un peu plus de délai. Le trafic
dans Tailscale est chiffré. ✅ Testé avec l'iPhone en données mobiles (environ 30 ms de plus).

## Essayer sans lunettes (faux pont)

```bash
pip install -e "rayban/agent-harness[mcp,test]"
python -m cli_anything.rayban.tests.mock_bridge --token test
# dans un autre terminal
cli-anything-rayban --url http://127.0.0.1:8790 --token test camera photo
```

`--no-camera` simule un compte Apple gratuit ; `--realtime` fait durer `listen` et `say` en vrai.

## Vie privée et sécurité

- Les lunettes et l'ordinateur parlent sur ton **réseau local** (tes phrases, et les photos ou fichiers
  que tu lui demandes de regarder, partent ensuite chez Anthropic quand tu parles à Claude). Le projet n'a aucun serveur.
  `~/.cli-anything-rayban/talk.log` garde des durées et des scores de voix, jamais tes paroles. La transcription utilise `SFSpeechRecognizer` d'Apple, qui peut envoyer l'audio à Apple
  selon la langue et l'appareil. Le mode conversation transcrit sur l'iPhone quand la langue le
  permet, et ne transmet ni ne garde les enregistrements. Le texte adressé à Claude va chez Anthropic.
- Toutes les routes sauf `GET /v1/ping` exigent le **jeton** affiché dans l'app (« Nouveau jeton »
  pour le changer). Le trafic est en HTTP simple : uniquement sur un réseau de confiance, n'expose
  jamais le port 8790 sur Internet.
- Le serveur MCP interdit au modèle de prendre une photo ou d'écouter sans que tu le demandes.
- Mode conversation avec `--access pc` : lis l'avertissement de
  [Laisser Claude voir et utiliser ton ordinateur](#laisser-claude-voir-et-utiliser-ton-ordinateur---access-pc).
- Respecte les personnes autour de toi et la loi sur les enregistrements.

## Dépannage

| Symptôme | À vérifier |
|---|---|
| `unreachable` | Même réseau local ? App ouverte au premier plan ? Bonne IP (elle peut changer : regarde l'URL dans l'app) ? Certaines box isolent les appareils entre eux. |
| Le mode développeur refuse de s'activer dans Meta AI | Compte développeur vérifié ? Meta AI connecté avec le compte de test désigné ? Voir l'[étape 3](#3-compte-développeur-meta-et-mode-développeur). |
| Sideloadly ne voit pas l'iPhone (Windows) | Remplace l'iTunes du Microsoft Store et installe *Apple Mobile Device Support*, voir l'[étape 2](#2-installer-sur-liphone). |
| `unauthorized` | Le jeton a changé : recopie-le depuis l'app. |
| `not_registered` | « Connecter les lunettes » puis accepter dans Meta AI. Mode développeur Meta AI activé ? |
| `no_device` | Lunettes éteintes, dans l'étui, ou pas connectées à l'iPhone. |
| `camera_unavailable` | La liaison caméra a échoué : WiFi avec `RayBanBridge.ipa` (compte payant requis), Bluetooth avec `RayBanBridge-gratuit.ipa` (expérimental). |
| `app_in_background` / `Session activation failed` | iOS a bloqué le son : ouvre RayBan Bridge à l'écran une fois. `status` le signale quand `background_audio` est coupé. |
| `permission_denied` | Autorise caméra / micro / reconnaissance vocale dans l'app ou les Réglages iOS. |
| Transcription vide | Règle `lang` sur ta langue ; vérifie avec `status` que la sortie audio est bien les lunettes. |
| L'app ne s'ouvre plus après une semaine | Signature Apple ID gratuite expirée : réinstalle avec Sideloadly. |
| La compilation iOS échoue dans Actions | Télécharge l'artefact `build-log` et ouvre un ticket avec les lignes `error:`. |

## Contribuer

Voir [CONTRIBUTING.md](CONTRIBUTING.md). Le plus utile : un **retour de test sur matériel**. Ouvre
un ticket avec le modèle *Hardware test report*.

### Matériel testé

| Lunettes | Téléphone | Compte Apple | Ordinateur | Marche | Pas encore testé |
|---|---|---|---|---|---|
| Ray-Ban Meta | iPhone | Gratuit | Windows 10 (câble vers la box) | état, `say`, `listen`, photo par Bluetooth, `talk` avec Claude | flux vidéo, caméra WiFi, `talk --access pc` à la voix (testé avec `--keyboard`) |

Ajoute ta configuration avec un retour de test : elle sera listée ici.

## Licence

[MIT](LICENSE) pour le code de ce dépôt. Le SDK Meta garde sa propre licence et ses conditions.
`utils/repl_skin.py` vient de CLI-Anything (Apache 2.0).
