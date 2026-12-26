"""Faux `claude -p --input-format stream-json` pour tester ClaudeAgentBrain sans Claude.

- « commande … » : demande la permission d'utiliser Bash, puis dit si c'est fait ;
- « message plus tard » : répond, puis envoie un résultat spontané (comme un message
  d'une autre session) ;
- « croisé » : un résultat venu d'ailleurs arrive juste avant l'accusé de réception ;
- « phrases » : la réponse arrive par morceaux, comme avec --include-partial-messages ;
- « lent » : ne répond pas avant 5 s ;
- « secret » : demande à lire un dossier de mots de passe ;
- « erreur » : renvoie un résultat en erreur ;
- « quitte » : s'arrête sans répondre ;
- sinon : « Réponse à : <phrase> (tour N) ».
"""

import json
import sys
import time


def out(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    turn = 0
    out({"type": "system", "subtype": "init"})
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if msg.get("type") != "user":
            continue
        text = msg["message"]["content"]
        low = text.lower()
        turn += 1
        if "croisé" in low:
            out({"type": "result", "is_error": False, "result": "Message de la session Jarvis."})
        out({"type": "user", "uuid": msg.get("uuid"), "isReplay": True, "message": msg["message"]})
        if "commande" in low:
            out({"type": "control_request", "request_id": f"r{turn}",
                 "request": {"subtype": "can_use_tool", "tool_name": "Bash",
                             "input": {"command": "echo salut", "description": "Dire salut"}}})
            reply = json.loads(sys.stdin.readline())
            behavior = reply["response"]["response"]["behavior"]
            out({"type": "result", "is_error": False,
                 "result": "C'est fait." if behavior == "allow" else "Je ne l'ai pas fait."})
        elif "message plus tard" in low:
            out({"type": "result", "is_error": False, "result": "J'attends la réponse."})
            time.sleep(0.3)
            out({"type": "result", "is_error": False, "result": "La session Jarvis dit : tout va bien."})
        elif "phrases" in low:
            def event(**e):
                out({"type": "stream_event", "event": e})
            event(type="message_start")
            for piece in ("Je rega", "rde ça. "):
                event(type="content_block_delta", delta={"type": "text_delta", "text": piece})
            event(type="message_stop")
            event(type="message_start")
            for piece in ("Première phrase", ". Deux", "ième phrase. Fin"):
                event(type="content_block_delta", delta={"type": "text_delta", "text": piece})
                time.sleep(0.05)
            event(type="message_stop")
            out({"type": "result", "is_error": False, "result": "Première phrase. Deuxième phrase. Fin"})
        elif "lent" in low:
            time.sleep(5)
            out({"type": "result", "is_error": False, "result": "Trop tard."})
        elif "secret" in low:
            out({"type": "control_request", "request_id": f"r{turn}",
                 "request": {"subtype": "can_use_tool", "tool_name": "Read",
                             "input": {"file_path": "C:\\Users\\x\\.ssh\\id_rsa"}}})
            reply = json.loads(sys.stdin.readline())["response"]["response"]
            out({"type": "result", "is_error": False, "result": f"{reply['behavior']} : {reply.get('message')}"})
        elif "erreur" in low:
            out({"type": "result", "is_error": True, "result": "panne"})
        elif "quitte" in low:
            return
        else:
            out({"type": "assistant", "message": {"content": [{"type": "text", "text": "..."}]}})
            out({"type": "result", "is_error": False, "result": f"Réponse à : {text} (tour {turn})"})


if __name__ == "__main__":
    main()
