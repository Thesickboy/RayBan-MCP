# Protocole du pont RayBan Bridge (v1)

Contrat HTTP entre l'app iPhone **RayBan Bridge** (qui parle aux lunettes via le
SDK Meta Wearables Device Access Toolkit) et tout client sur le réseau local
(la CLI `cli-anything-rayban`, le serveur MCP, ou n'importe quel autre outil).

L'app iPhone est le **serveur**. Elle affiche à l'écran son adresse
(`http://192.168.x.y:8790`) et un **jeton** à recopier côté PC.

## Généralités

- Base : `http://<ip-iphone>:8790/v1`
- Authentification : en-tête `Authorization: Bearer <jeton>` sur toutes les
  routes sauf `GET /v1/ping`. Jeton absent ou faux → `401`.
- Erreurs : code HTTP non-2xx + corps JSON
  `{"error": {"code": "<code_machine>", "message": "<phrase lisible>"}}`
- Codes d'erreur connus :

| code | HTTP | sens |
|---|---|---|
| `unauthorized` | 401 | jeton absent ou faux |
| `not_registered` | 409 | l'app n'est pas enregistrée auprès de Meta AI |
| `no_device` | 409 | aucune paire de lunettes connectée |
| `permission_denied` | 403 | permission caméra / micro refusée dans Meta AI |
| `camera_unavailable` | 409 | la caméra ne peut pas démarrer (WiFi des lunettes, capacité Hotspot absente…) |
| `no_frame` | 409 | pas encore d'image dans le flux |
| `busy` | 409 | une capture est déjà en cours (les écoutes, voix et sons attendent leur tour : 3 s pour une écoute, 45 s pour `say`/`play`) |
| `app_in_background` | 409 | iOS refuse le son : l'audio d'arrière-plan a été coupé (appel, autre app…), rouvrir l'app |
| `timeout` | 504 | les lunettes n'ont pas répondu à temps |
| `bad_request` | 400 | paramètre invalide (413 si la requête dépasse 25 Mo) |
| `internal` | 500 | autre erreur (message = description du SDK) |

## Routes

### `GET /v1/ping` (sans jeton)
`200 {"app": "rayban-bridge", "protocol": 1}` — sert à vérifier qu'on parle bien au pont.

### `GET /v1/status`
```json
{
  "app": "rayban-bridge",
  "protocol": 1,
  "version": "0.1.0",
  "registration": "registered | available | registering | unavailable",
  "device": {"connected": true, "name": "Ray-Ban Meta"},
  "session": "idle | starting | started | paused | stopping | stopped | none",
  "stream": {"state": "stopped | waitingForDevice | starting | streaming | paused | stopping",
              "resolution": "low | medium | high", "fps": 15,
              "last_frame_age_ms": 120},
  "camera_available": true,
  "audio_route": "glasses | phone | other",
  "background_audio": true,
  "can_play": true
}
```

`background_audio` (facultatif, ponts récents) : la session audio reste active en
permanence (son silencieux en boucle), si bien que `say` et l'API marchent app en
arrière-plan ou écran verrouillé. `false` : rouvrir l'app au premier plan.

### `POST /v1/stream/start`
Corps optionnel : `{"resolution": "low|medium|high", "fps": 2|7|15|24|30}`
(défaut `medium`, `15`). Démarre la session et le flux caméra si besoin.
Idempotent : renvoie `200 {"stream": {...}}` même si le flux tournait déjà.

### `POST /v1/stream/stop`
Arrête le flux (la session reste ouverte). Idempotent. `200 {"stream": {...}}`.

### `GET /v1/frame`
Dernière image du flux. `200` `Content-Type: image/jpeg`, en-têtes
`X-Frame-Age-Ms`, `X-Width`, `X-Height`. `409 no_frame` si le flux ne tourne pas.

### `POST /v1/photo`
Corps optionnel : `{"timeout_s": 15}`. Prend une photo (capture pendant le flux ;
le pont démarre le flux tout seul s'il était arrêté, puis le laisse dans son état
d'origine). `200` `Content-Type: image/jpeg`, en-têtes `X-Width`, `X-Height`.

### `POST /v1/listen`
Corps : `{"seconds": 5, "lang": "fr-FR", "transcribe": true, "source": "auto|glasses|bluetooth|phone"}`
- `seconds` : 1 à 60.
- `source` :
  - `glasses` / `bluetooth` : micro des lunettes, vues comme casque Bluetooth (HFP)
    de l'iPhone — c'est ce que fait l'exemple officiel `CameraAccess` de Meta, et ça
    marche sans la capacité Hotspot. Erreur `no_device` si aucun micro Bluetooth ;
  - `phone` : micro de l'iPhone ; les lunettes restent en Bluetooth haute qualité
    (A2DP), la musique n'est pas coupée ;
  - `auto` (défaut) : micro des lunettes s'il est là, sinon micro de l'iPhone
    (`source` vaut alors `phone` dans la réponse). App en arrière-plan pendant
    qu'une autre app joue du son : iOS refuse le mode appel des lunettes, le pont
    prend alors le micro de l'iPhone.
- La transcription s'arrête au bout de 15 s (résultat vide) si la reconnaissance bloque.
- La transcription est faite sur l'iPhone (reconnaissance vocale d'Apple).
- Champs facultatifs (mode conversation) ; un pont plus ancien les ignore :
  - `until_silence` (défaut `false`) : s'arrête quand la personne se tait. `seconds`
    devient la durée **maximale** de la phrase ;
  - `silence_s` (défaut 1.2, de 0.3 à 5) : silence qui termine la phrase ;
  - `wait_s` (défaut 8, de 1 à 30) : attente maximale du premier mot ;
  - `cue` (défaut `false`) : bip court quand l'écoute commence ;
  - `hints` : mots à reconnaître en priorité, ex. `["Claude", "Ollama"]` ;
  - `include_audio` (défaut `true`) : `false` = pas de `audio_wav_b64` dans la réponse.
- Avec `until_silence`, la transcription se fait sur l'iPhone sans passer par Apple
  quand la langue le permet.

Réponse `200` :
```json
{"transcript": "texte reconnu", "lang": "fr-FR", "source": "bluetooth",
 "seconds": 5.0, "speech": true, "sample_rate": 16000, "audio_wav_b64": "<WAV mono 16 bits en base64>"}
```

### `POST /v1/play`
Corps : `{"audio_b64": "<WAV, MP3 ou M4A en base64>"}`. Joue le son dans les lunettes
(voix fabriquée sur l'ordinateur) et répond à la fin :
`200 {"played": true, "duration_s": 2.4, "audio_route": "glasses"}`. Même gestion de
l'arrière-plan que `/v1/say`. Ponts récents seulement (`"can_play": true` dans
`/v1/status`) ; un ancien pont répond `404 not_found`, et la CLI retombe alors sur `/v1/say`.

### `POST /v1/wake` (écoute continue)
Le micro de l'iPhone reste ouvert en permanence dans une seule configuration audio (lecture +
enregistrement, sortie Bluetooth A2DP, mélangée aux autres apps) : la musique n'est jamais coupée.
Cette requête attend le mot de réveil, joue le bip, puis écoute la demande jusqu'au silence.
Le mot est cherché par la reconnaissance vocale d'Apple, sur l'iPhone quand la langue le permet,
et seulement pendant la requête.

Corps : `{"words": ["claude", "ollama"], "lang": "fr-FR", "timeout_s": 12, "silence_s": 1.2,
"wait_s": 6, "max_seconds": 30, "cue": true, "include_audio": true, "hints": []}`
(`timeout_s` 1 à 55 : attente maximale du mot).

Réponse `200` : `{"woke": true, "word": "claude", "transcript": "Claude, …", "source": "phone",
"seconds": 3.2, "speech": true, "sample_rate": 16000, "audio_wav_b64": "…"}` ; sans mot de réveil
dans le délai : `{"woke": false, …}`. L'audio contient les 2,5 s d'avant le mot de réveil
(« Claude, aide-moi… » dit d'une traite arrive entier). Pendant l'écoute continue, `/v1/listen`
écoute la phrase suivante par le même micro, et `/v1/say` / `/v1/play` n'arrêtent pas le micro
(il est mis en sourdine pendant que les lunettes parlent). Erreur `app_in_background` si l'écoute
a été arrêtée (appel, Siri) : rouvrir l'app la relance. `/v1/status` : `can_wake`,
`wake_listening`, `wake_mic` (choix : `glasses` ou `phone`), `wake_input` (micro réellement utilisé).

`POST /v1/wake_mic {"mic": "glasses"|"phone"}` change le micro de l'écoute continue. `glasses`
(défaut) : micro des lunettes, le Bluetooth reste en mode appel (la musique continue en qualité
« appel ») ; `phone` : micro de l'iPhone, musique en haute qualité.

### `POST /v1/mic/close`
Ferme le micro à la fin d'une conversation. Le micro s'ouvre à la première écoute « jusqu'au
silence » (ou `/v1/wake`), app à l'écran, et se ferme seul après 3 minutes sans demande. Erreurs :
`app_in_background` (micro fermé, app en arrière-plan) et `mic_off` (coupé par l'utilisateur dans
l'app : ne pas insister). `/v1/status` : `mic_allowed`, `network`.

### `POST /v1/say`
Corps : `{"text": "Bonjour", "lang": "fr-FR", "rate": 0.5}`.
Lit le texte à voix haute (synthèse vocale iOS), le son sort dans les lunettes
quand elles sont la sortie audio active. Répond **une fois la phrase finie** :
`200 {"spoken": true, "duration_s": 1.4, "audio_route": "glasses"}`.
