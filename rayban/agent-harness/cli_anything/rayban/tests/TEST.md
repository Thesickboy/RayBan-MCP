# Tests — cli-anything-rayban

## Ce qui est couvert

**test_core.py (unitaires, 25 cas)**
- Médias : lecture des dimensions JPEG (SOF), rejet d'un non-JPEG, infos WAV, rejet d'un non-WAV.
- Configuration : priorité option > env > fichier > défaut, clé inconnue refusée, jeton masqué.
- Client : normalisation d'URL (IP nue, port, slash), erreur claire si non configuré /
  injoignable, jeton refusé (401).
- Opérations contre le faux pont : status prêt / avec problèmes, photo enregistrée et
  valide, snapshot exige le flux, validation fps, caméra indisponible (compte Apple
  gratuit) avec repli audio Bluetooth, écoute (transcription + WAV), parole, bornes.

**test_full_e2e.py (sous-processus, 10 cas + 3 sur vraies lunettes)**
- CLI installée (`cli-anything-rayban --json …`) : status, photo → vrai JPEG sur disque,
  cycle flux/snapshot, écoute + parole, accents UTF-8, config set/test, mauvais jeton.
- Serveur MCP (`cli-anything-rayban-mcp`) piloté par un vrai client MCP stdio :
  liste des 6 outils, `glasses_look` renvoie un bloc image JPEG, écoute/parole/flux/
  snapshot, erreur remontée comme erreur d'outil.
- `test_real_*` (ignorés sans `RAYBAN_E2E_REAL=1`) : status, photo, parole + écoute sur
  les vraies lunettes.

**test_talk.py (mode conversation, 38 cas)**
- À qui on parle : « Claude, … », « au lama … », « passe en local », faux positifs (« Claude Monet »).
- Boucle : changement de cerveau, historiques séparés, veille, panne, réponse lente, répéter, oublier.
- Cerveaux : faux Ollama (HTTP), `claude` simulé (seule la recherche web est permise), CLI en sous-processus.

**ios/Tests/SilenceDetectorCheck.swift (CI macOS, 8 cas)** : fin de phrase sur signaux simulés.

## Limite honnête

Sans iPhone, tout tourne contre `mock_bridge.py`, qui imite le protocole
(`docs/bridge-protocol.md`) mais **pas** les lunettes. Ces tests prouvent que la CLI et
le MCP respectent le contrat ; seuls les `test_real_*` prouvent la chaîne complète.

## Derniers résultats (2026-12-17, Windows 10, Python 3.10.2, mcp 2.3.0)

```
74 passed, 3 skipped
```
