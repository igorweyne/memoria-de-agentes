"""Filtro de dado de aluno. Roda ANTES de qualquer coisa sair do computador.

Dado de aluno (menor de idade) nunca sai do computador. Uma sessão barrada fica fora
inteira: não vai ao Supabase, ao Haiku nem à Voyage. Ela fica registrada só
localmente (dados/barradas.jsonl), com o motivo, para revisão.

Três redes, da mais forte para a mais fraca:
1. a pasta onde a sessão rodou;
2. os caminhos que as ferramentas tocaram (ler a planilha do Painel já barra,
   mesmo que o resultado da leitura nunca entre no banco);
3. termos sensíveis no texto da conversa.
Na dúvida, barra: perder uma sessão custa menos que vazar dado de menor.
"""
import json
import re
import unicodedata
from pathlib import Path

# Pastas, caminhos e termos de cada instituição ficam num arquivo local, fora do Git:
# filtro_local.json (modelo em filtro_local.exemplo.json). Sem ele, valem só os termos gerais.
_LOCAL = Path(__file__).resolve().parent.parent / "filtro_local.json"


def _local():
    try:
        return json.loads(_LOCAL.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


_CFG = _local()
# Sessão aberta numa destas pastas fica fora.
PASTAS_BLOQUEADAS = tuple(_CFG.get("pastas_bloqueadas", ()))
# Sessão que toca (ou cita) um destes caminhos fica fora.
CAMINHOS_BLOQUEADOS = tuple(_CFG.get("caminhos_bloqueados", ()))

# Termos sensíveis no texto (sem acento, minúsculo).
# "aluno" sozinho NÃO barra: aparece em toda conversa sobre o próprio filtro.
# O que barra é aluno seguido de nome próprio (ALUNO_COM_NOME, abaixo) e os termos fortes.
TERMOS = {
    "matricula": re.compile(r"\bmatriculas?\b"),
    "responsavel": re.compile(r"\bresponsave(?:l|is)\b"),
    "presenca": re.compile(r"\bpresencas?\b"),
    "nota (de prova)": re.compile(r"\bnotas? (?:d[oa]s? )?(?:simulado|prova|redacao|aluno)s?\b"),
}
for _t in _CFG.get("termos", ()):
    TERMOS[_t] = re.compile(r"\b" + re.escape(_t) + r"\b")


# "aluno Fulano", "a aluna Maria", "alunos João e Ana": aluno seguido de palavra
# com inicial maiúscula. Roda no texto original, com maiúsculas e acentos.
ALUNO_COM_NOME = re.compile(
    r"\b[Aa]lun[oa]s?\s+(?:[Dd][oa]s?\s+|[Dd]e\s+)?[A-ZÀ-Ý][a-zà-ÿ]{2,}")


def normalizar(texto):
    sem_acento = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return sem_acento.lower().replace("\\", "/")


def avaliar(sessao):
    """Devolve (pode_enviar, motivos). Motivos vazios = sessão limpa."""
    motivos = []

    cwd = normalizar(sessao.cwd)
    for pasta in PASTAS_BLOQUEADAS:
        if pasta in cwd:
            motivos.append(f"pasta: {pasta}")

    tocados = normalizar(" ".join(sorted(sessao.caminhos_tocados)))
    texto = normalizar("\n".join(t.usuario + "\n" + t.claude for t in sessao.trocas))
    for caminho in CAMINHOS_BLOQUEADOS:
        if caminho in tocados:
            motivos.append(f"ferramenta tocou: {caminho}")
        elif caminho in texto:
            motivos.append(f"texto cita: {caminho}")

    original = "\n".join(t.usuario + "\n" + t.claude for t in sessao.trocas)
    n = len(ALUNO_COM_NOME.findall(original))
    if n:
        motivos.append(f"termo: aluno com nome ({n}x)")

    for nome, padrao in TERMOS.items():
        n = len(padrao.findall(texto))
        if n:
            motivos.append(f"termo: {nome} ({n}x)")

    return (not motivos, motivos)
