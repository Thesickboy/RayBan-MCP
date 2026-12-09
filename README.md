# RayBan-MCP

Connecter des lunettes **Ray-Ban Meta** à Claude (ou à n'importe quel agent) :
voir ce que tu vois, écouter, parler dans les lunettes.

```
Lunettes ──BT + WiFi──> iPhone : app « RayBan Bridge » (SDK Meta Wearables 1.1.0)
                                   │  HTTP sur le WiFi local (docs/bridge-protocol.md)
                                   ▼
PC : cli-anything-rayban (harnais CLI-Anything) ──> serveur MCP « rayban » ──> Claude
```

| Dossier | Contenu |
|---|---|
| `ios/` | App iPhone pont (Swift/SwiftUI), projet XcodeGen |
| `rayban/agent-harness/` | CLI `cli-anything-rayban` + serveur MCP + faux pont + tests |
| `skills/cli-anything-rayban/SKILL.md` | Skill pour agents (format CLI-Anything) |
| `docs/bridge-protocol.md` | Contrat HTTP iPhone ↔ PC |
| `.github/workflows/` | Compilation iOS sur Mac GitHub + tests Python |

## Ce qui marche selon ton compte Apple

Le SDK Meta fait passer la **caméra** par le WiFi des lunettes, ce qui exige la
capacité iOS « Hotspot Configuration ». Apple ne la donne **qu'aux comptes
développeur payants** (99 €/an).

| Fonction | Apple ID gratuit (Sideloadly, 7 jours) | Apple Developer Program |
|---|---|---|
| Parler dans les lunettes (`say`) | ✓ | ✓ |
| Écouter le micro + transcription (`listen`) | ✓ (Bluetooth HFP) | ✓ |
| Photo / flux vidéo (`photo`, `snapshot`) | ✗ `camera_unavailable` | ✓ |

## Mise en route

### 1. Compiler l'app iPhone (sans Mac)

Pousse ce dépôt sur GitHub : l'action **iOS — compiler l'app RayBan Bridge**
tourne sur un Mac de GitHub et produit l'artefact `RayBanBridge-ipa`.

### 2. Installer sur l'iPhone depuis Windows

1. Installe [Sideloadly](https://sideloadly.io) et iTunes (version Apple, pas Store).
2. Branche l'iPhone en USB, ouvre Sideloadly, glisse `RayBanBridge.ipa`, entre ton Apple ID.
3. Sur l'iPhone : Réglages > Général > VPN et gestion de l'appareil > faire confiance.
4. Active le **mode développeur iOS** (Réglages > Confidentialité > Mode développeur) si demandé.

Avec un Apple ID gratuit, l'app expire au bout de 7 jours : refais l'étape 2.

### 3. Préparer Meta AI (une fois)

Dans l'app **Meta AI** : Réglages > Infos de l'app > tape 5 fois sur le numéro de
version > active **Mode développeur**. Lunettes à jour et connectées.

### 4. Dans RayBan Bridge

1. « Connecter les lunettes » (ouvre Meta AI, accepte, revient).
2. « Autoriser la caméra » et « Autoriser micro + reconnaissance vocale ».
3. Note l'**URL** et le **jeton** affichés (bouton « Copier la commande… »).
4. Laisse l'app **ouverte au premier plan**.

### 5. Côté PC

```powershell
cd B:\RayBan-MCP
.venv\Scripts\cli-anything-rayban config set --url http://<ip-iphone>:8790 --token <jeton>
.venv\Scripts\cli-anything-rayban status
.venv\Scripts\cli-anything-rayban audio say "Bonjour"
claude mcp add rayban --scope user -- B:\RayBan-MCP\.venv\Scripts\cli-anything-rayban-mcp.exe
```

Ensuite, dans Claude : « regarde ce que je vois », « écoute 10 secondes », « dis-moi
dans les lunettes… ».

## Essayer sans iPhone

```powershell
.venv\Scripts\python -m cli_anything.rayban.tests.mock_bridge --token test
.venv\Scripts\cli-anything-rayban --url http://127.0.0.1:8790 --token test camera photo
```

## Limites connues

- L'app doit rester au premier plan (iOS suspend le serveur et coupe la caméra en arrière-plan).
- SDK Meta en *developer preview* : mode développeur Meta AI obligatoire, rien de publiable.
- L'app iPhone n'a jamais été compilée en local (pas de Mac) : la première compilation
  GitHub Actions peut remonter des erreurs Swift à corriger.
