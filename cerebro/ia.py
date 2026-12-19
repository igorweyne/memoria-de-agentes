"""As duas IAs de fora: o Haiku (contexto de cada pedaço) e a Voyage (embedding).

Só recebem o que já está no banco, ou seja, o que já passou pelo filtro de aluno.
Nenhuma chave é impressa. Cada classe levanta ErroIA quando não está configurada,
e quem chama decide se pula o passo.

Haiku, dois caminhos (o primeiro que estiver configurado no .env):
  * ANTHROPIC_API_KEY  -> API de mensagens (paga, com teto de gasto na conta);
  * CLAUDE_CLI         -> caminho de um Claude Code com login próprio
                          (`claude -p`, pela assinatura). Roda numa pasta só dele,
                          sem salvar sessão, sem hooks, sem ferramentas e sem MCP,
                          para não virar sessão nova dentro do próprio cérebro.
"""
import json
import os
import shutil
import subprocess
import urllib.error
import urllib.request

from . import config

MODELO_HAIKU_API = "claude-haiku-5-5"
MODELO_VOYAGE = "voyage-4"
DIMENSOES = 1024
PASTA_HAIKU = config.DADOS / "haiku"   # cwd do `claude -p`; o worker ignora sessões daqui


class ErroIA(Exception):
    pass


def _post_json(url, corpo, cabecalhos, timeout=120):
    req = urllib.request.Request(url, data=json.dumps(corpo).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **cabecalhos})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise ErroIA(f"{url.split('/')[2]}: HTTP {e.code} {e.read().decode()[:300]}")
    except urllib.error.URLError as e:
        raise ErroIA(f"{url.split('/')[2]}: {e.reason}")


class Haiku:
    """Uma chamada de modelo, sem ferramentas. Recebe sistema e pedido, devolve texto."""

    def __init__(self, env=None):
        env = env if env is not None else config.ler_env()
        self.chave = env.get("ANTHROPIC_API_KEY", "")
        self.cli = env.get("CLAUDE_CLI", "") or shutil.which("claude") or ""
        if self.chave:
            self.caminho = "api"
        elif self.cli:
            self.caminho = "cli"
        else:
            raise ErroIA("Haiku sem caminho: preencha ANTHROPIC_API_KEY ou CLAUDE_CLI no .env")

    def __call__(self, sistema, pedido, max_tokens=4000):
        return self._api(sistema, pedido, max_tokens) if self.caminho == "api" else self._cli(sistema, pedido)

    def _api(self, sistema, pedido, max_tokens):
        r = _post_json("https://api.anthropic.com/v1/messages", {
            "model": MODELO_HAIKU_API, "max_tokens": max_tokens, "system": sistema,
            "messages": [{"role": "user", "content": pedido}],
        }, {"x-api-key": self.chave, "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in r.get("content", []) if b.get("type") == "text")

    def _cli(self, sistema, pedido):
        PASTA_HAIKU.mkdir(parents=True, exist_ok=True)
        cmd = [self.cli, "-p", "--model", "haiku", "--no-session-persistence",
               "--setting-sources", "", "--strict-mcp-config", "--tools", "",
               "--system-prompt", sistema, "--output-format", "json"]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # sem janela sob pythonw
        # Sem as variáveis de uma sessão do app (proxy, modo simples): o CLI usa o login dele,
        # igual dentro e fora do app, e não se pendura na sessão que chamou.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}
        try:
            p = subprocess.run(cmd, input=pedido, capture_output=True, text=True, encoding="utf-8",
                               cwd=PASTA_HAIKU, timeout=600, creationflags=flags, env=env)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ErroIA(f"claude -p: {type(e).__name__}")
        try:
            r = json.loads(p.stdout)
        except ValueError:
            raise ErroIA(f"claude -p: saída não é JSON (código {p.returncode})")
        if r.get("is_error"):
            raise ErroIA(f"claude -p: {str(r.get('result'))[:200]}")
        return r.get("result", "")


class Voyage:
    """Embedding: 'document' para os pedaços, 'query' para a pergunta."""

    def __init__(self, env=None):
        env = env if env is not None else config.ler_env()
        self.chave = env.get("VOYAGE_API_KEY", "")
        if not self.chave:
            raise ErroIA("Voyage sem chave: preencha VOYAGE_API_KEY no .env")

    def __call__(self, textos, tipo="document"):
        r = _post_json("https://api.voyageai.com/v1/embeddings", {
            "input": textos, "model": MODELO_VOYAGE, "input_type": tipo,
            "output_dimension": DIMENSOES,
        }, {"Authorization": f"Bearer {self.chave}"})
        dados = sorted(r["data"], key=lambda d: d["index"])
        self.tokens = r.get("usage", {}).get("total_tokens", 0)
        return [d["embedding"] for d in dados]


def ligado(env=None):
    """O envio automático para fora só roda com CEREBRO_ENRIQUECER=sim no .env (decisão do Igor)."""
    env = env if env is not None else config.ler_env()
    return env.get("CEREBRO_ENRIQUECER", "").strip().lower() == "sim"
