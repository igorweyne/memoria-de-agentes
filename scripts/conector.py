"""Ponto de entrada do conector cerebro para o Claude Code (rodar com python -I).

Põe a raiz do repositório no caminho e chama cerebro.conector. A identidade vem
de CEREBRO_IDENTIDADE (igor ou agente), definida no registro do servidor MCP.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cerebro import conector  # noqa: E402

if __name__ == "__main__":
    conector.main()
