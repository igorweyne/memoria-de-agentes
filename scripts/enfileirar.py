"""Hook SessionEnd: põe a sessão na fila do worker. Nada mais.

Escreve fila/<session_id>.json só com o ID, o caminho do .jsonl e a pasta.
Nunca copia texto da conversa. Sai sempre com 0, para nunca atrapalhar o app.
"""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

FILA = Path(__file__).resolve().parent.parent / "fila"


def main():
    try:
        d = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
        sid = str(d.get("session_id", ""))
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", sid) or not d.get("transcript_path"):
            return
        FILA.mkdir(exist_ok=True)
        item = {
            "session_id": sid,
            "transcript_path": d["transcript_path"],
            "cwd": d.get("cwd", ""),
            "motivo": d.get("reason", ""),
            "quando": datetime.now(timezone.utc).isoformat(),
        }
        tmp = FILA / f"{sid}.tmp"
        tmp.write_text(json.dumps(item, ensure_ascii=False), encoding="utf-8")
        tmp.replace(FILA / f"{sid}.json")   # um arquivo por sessão: hooks simultâneos não se misturam
    except Exception:
        pass


if __name__ == "__main__":
    main()
    sys.exit(0)
