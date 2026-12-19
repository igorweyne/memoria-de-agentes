"""Caminhos e configuração lidos do .env (nunca impressos)."""
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
FILA = RAIZ / "fila"            # um arquivo por sessão, escrito pelo hook SessionEnd
DADOS = RAIZ / "dados"          # estado local e sessões barradas; fora do Git
SESSOES = Path(os.path.expanduser("~")) / ".claude" / "projects"

# Pasta do agente: toda sessão aberta nela pertence à identidade "agente".
PASTA_AGENTE = Path(os.environ.get("CEREBRO_PASTA_AGENTE") or Path.home() / "Projetos" / "assistente")

# Sessão parada há menos que isto pode ainda estar em uso: a varredura espera.
MINUTOS_PARADA = 10


def ler_env(caminho=None):
    env = {}
    arq = Path(caminho) if caminho else RAIZ / ".env"
    if not arq.exists():
        return env
    for linha in arq.read_text(encoding="utf-8-sig").splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            k, v = linha.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env
