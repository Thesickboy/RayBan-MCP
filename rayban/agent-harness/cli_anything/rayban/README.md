# cli-anything-rayban

Harnais [CLI-Anything](https://github.com/HKUDS/CLI-Anything) + serveur MCP pour
lunettes Ray-Ban Meta.

```
Lunettes ─BT/WiFi─> iPhone (app RayBan Bridge, SDK Meta) ─HTTP WiFi─> cette CLI / ce MCP ─> Claude ou autre
```

## Installer

```powershell
git clone https://github.com/Thesickboy/RayBan-MCP.git
cd RayBan-MCP
python -m venv .venv
.venv\Scripts\pip install -e "rayban/agent-harness[mcp,test]"
```

## Configurer (une fois)

Ouvre l'app RayBan Bridge sur l'iPhone, elle affiche son adresse et un jeton :

```powershell
.venv\Scripts\cli-anything-rayban config set --url http://192.168.1.20:8790 --token ABC123
.venv\Scripts\cli-anything-rayban config test
.venv\Scripts\cli-anything-rayban status
```

Variables d'environnement équivalentes : `RAYBAN_BRIDGE_URL`, `RAYBAN_BRIDGE_TOKEN`,
`RAYBAN_CAPTURES_DIR`, `RAYBAN_LANG`, `RAYBAN_CONFIG` (chemin du fichier).

## Utiliser

```powershell
cli-anything-rayban                      # mode interactif
cli-anything-rayban --json camera photo  # photo → JSON avec le chemin du JPEG
cli-anything-rayban --json audio listen -s 5
cli-anything-rayban audio say "Bonjour"
```

## Brancher sur Claude Code (MCP)

```powershell
claude mcp add rayban --scope user -- C:\chemin\vers\RayBan-MCP\.venv\Scripts\cli-anything-rayban-mcp.exe
```

Outils exposés : `glasses_status`, `glasses_look`, `glasses_snapshot`,
`glasses_stream`, `glasses_listen`, `glasses_say`.

## Essayer sans iPhone (faux pont)

```powershell
.venv\Scripts\python -m cli_anything.rayban.tests.mock_bridge --token test
# autre terminal :
cli-anything-rayban --url http://127.0.0.1:8790 --token test camera photo
```

`--no-camera` simule une app signée sans capacité Hotspot (compte Apple gratuit).

## Tests

```powershell
cd rayban\agent-harness
..\..\.venv\Scripts\python -m pytest
```

Voir `tests/TEST.md`. Les tests `real_*` tournent contre les vraies lunettes avec
`RAYBAN_E2E_REAL=1`.
