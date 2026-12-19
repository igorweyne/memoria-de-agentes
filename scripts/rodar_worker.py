"""Roda o worker como a tarefa agendada faz: a fila, a varredura e, se ligado, o enriquecimento.

Pensado para pythonw.exe (sem janela). A saída vai para logs/worker.log, que
fica só no computador (ignorado pelo Git). O log tem IDs, contagens e motivos
de bloqueio, nunca o texto das conversas.
"""
import contextlib
import sys
import traceback
from datetime import datetime
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

LOG = RAIZ / "logs" / "worker.log"
LIMITE_LOG = 1_000_000   # ~1 MB; depois disso, começa de novo


def main():
    LOG.parent.mkdir(exist_ok=True)
    if LOG.exists() and LOG.stat().st_size > LIMITE_LOG:
        LOG.replace(LOG.with_suffix(".log.anterior"))
    from cerebro import ia, worker
    # Uma linha por vez: a tarefa do Windows mata o processo aos 10 minutos, e o que
    # ficasse no buffer se perderia.
    with LOG.open("a", encoding="utf-8", buffering=1) as f, contextlib.redirect_stdout(f), contextlib.redirect_stderr(f):
        print(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}")
        comandos = ["fila", "varrer", "reunioes"]
        # Mandar pedaços ao Haiku e à Voyage só depois do sim do Igor: CEREBRO_ENRIQUECER=sim no .env.
        if ia.ligado():
            comandos.append("enriquecer")
        for comando in comandos:
            try:
                # Fatos param de começar lote novo aos 7 minutos (limite da tarefa: 10).
                worker.main([comando, "--minutos", "7"] if comando == "enriquecer" else [comando])
            except Exception:
                traceback.print_exc()


if __name__ == "__main__":
    main()
