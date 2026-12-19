"""Lê o .jsonl de uma sessão do Claude Code e devolve só a conversa.

Fica: o texto que o usuário escreveu e o texto que o Claude respondeu.
Sai: resultado de ferramenta (conteúdo de arquivo lido, onde mora dado de aluno),
chamada de ferramenta, raciocínio interno, avisos do sistema, subagentes,
resumos de compactação e linhas de controle do app.

O formato do .jsonl é interno e muda entre versões: o leitor ignora o que não
entende em vez de quebrar. Os caminhos que as ferramentas tocaram são guardados
à parte, só para o filtro de aluno; nunca vão para o banco.
"""
import json
import re
from dataclasses import dataclass, field

# Blocos que o app injeta na mensagem do usuário e que não são fala dele.
_BLOCOS_DE_SISTEMA = re.compile(
    r"<(system-reminder|task-notification|local-command-caveat|local-command-stdout|"
    r"local-command-stderr|command-name|command-message|command-args|agent-message|"
    r"artifact-view-context|scheduled-task|tools-used-before-summary|user-prompt-submit-hook)"
    r"\b[^>]*>.*?</\1>",
    re.S,
)
# Envelope de texto colado: fica o conteúdo, sai a etiqueta.
_ETIQUETA_COLADO = re.compile(r"</?pasted_content\b[^>]*>")
# Marca que o app escreve quando o usuário interrompe o Claude: não é fala de ninguém.
_INTERROMPIDO = re.compile(r"^\[Request interrupted by user[^\]]*\]\s*", re.M)


@dataclass
class Troca:
    """Uma mensagem do usuário e tudo que o Claude respondeu em texto até a próxima."""
    usuario: str
    claude: str = ""
    inicio: str = ""   # timestamp ISO da mensagem do usuário
    uuid: str = ""     # uuid da linha que abriu a troca; cópia (bifurcação, retomada) traz o mesmo


@dataclass
class Sessao:
    session_id: str = ""
    cwd: str = ""
    titulo: str = ""
    inicio: str = ""
    fim: str = ""
    trocas: list = field(default_factory=list)
    caminhos_tocados: set = field(default_factory=set)   # só para o filtro
    linhas_ilegiveis: int = 0


def _texto_do_usuario(conteudo):
    if isinstance(conteudo, str):
        partes = [conteudo]
    elif isinstance(conteudo, list):
        partes = [b.get("text", "") for b in conteudo
                  if isinstance(b, dict) and b.get("type") == "text"]
    else:
        return ""
    texto = "\n".join(partes)
    texto = _BLOCOS_DE_SISTEMA.sub("", texto)
    texto = _ETIQUETA_COLADO.sub("", texto)
    texto = _INTERROMPIDO.sub("", texto)
    return texto.strip()


def _juntar_strings(valor, saida):
    """Coleta todos os textos dentro da entrada de uma ferramenta (caminhos, comandos)."""
    if isinstance(valor, str):
        saida.add(valor)
    elif isinstance(valor, dict):
        for v in valor.values():
            _juntar_strings(v, saida)
    elif isinstance(valor, list):
        for v in valor:
            _juntar_strings(v, saida)


def ler(caminho):
    s = Sessao()
    atual = None
    with open(caminho, encoding="utf-8", errors="replace") as arq:
        for linha in arq:
            try:
                d = json.loads(linha)
            except json.JSONDecodeError:
                s.linhas_ilegiveis += 1
                continue
            if not isinstance(d, dict):
                continue
            tipo = d.get("type")
            if tipo == "custom-title" and d.get("customTitle"):
                s.titulo = d["customTitle"]
                continue
            if tipo not in ("user", "assistant"):
                continue
            if d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary"):
                continue
            s.session_id = s.session_id or d.get("sessionId", "")
            s.cwd = s.cwd or d.get("cwd", "")
            ts = d.get("timestamp", "")
            if ts:
                s.inicio = s.inicio or ts
                s.fim = ts
            conteudo = (d.get("message") or {}).get("content")

            if tipo == "user":
                texto = _texto_do_usuario(conteudo)
                if texto:
                    atual = Troca(usuario=texto, inicio=ts, uuid=d.get("uuid", ""))
                    s.trocas.append(atual)
                continue

            # assistant: só blocos de texto; caminhos das ferramentas vão para o filtro
            if isinstance(conteudo, list):
                for b in conteudo:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text" and b.get("text", "").strip():
                        if atual is None:
                            atual = Troca(usuario="", inicio=ts, uuid=d.get("uuid", ""))
                            s.trocas.append(atual)
                        atual.claude = (atual.claude + "\n\n" + b["text"].strip()).strip()
                    elif b.get("type") == "tool_use":
                        _juntar_strings(b.get("input"), s.caminhos_tocados)
            elif isinstance(conteudo, str) and conteudo.strip() and atual is not None:
                atual.claude = (atual.claude + "\n\n" + conteudo.strip()).strip()
    return s


def privada(sessao):
    """#privado em qualquer mensagem do usuário esconde a sessão da outra identidade."""
    return any("#privado" in t.usuario.lower() for t in sessao.trocas)
