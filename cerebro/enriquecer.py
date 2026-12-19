"""Enriquecimento: contexto (Haiku) e embedding (Voyage) dos pedaços já gravados.

Roda só sobre o que está no banco, que já passou pelo filtro de aluno. Cada
identidade enriquece só os pedaços que são dela (o login é o do dono).

Contexto (Contextual Retrieval): uma chamada por sessão (ou por lote de até
LOTE pedaços), com a sessão inteira e a lista dos pedaços que faltam.

REGRA DE OURO: a memória não acrescenta nada. Todo contexto passa
por duas conferências antes de ir para o banco:
  1. regra mecânica (conferir_contexto): todo número e todo nome com maiúscula
     do contexto tem de estar na conversa, no título, na data ou na pasta; palavra
     de suposição ("provavelmente", "talvez"...) recusa;
  2. juiz: outra chamada ao Haiku, que confere frase por frase contra a conversa
     e recusa motivo, intenção, ligação ou resultado que ela não diz.
Recusado nas duas tentativas, o pedaço fica com contexto vazio ("") e segue só
com o próprio texto. Toda recusa fica registrada no computador, em
dados/contextos_recusados.jsonl, para auditoria.

Embedding: só depois do contexto, sobre "contexto + texto" (o mesmo que a busca
por palavra indexa). Se o contexto muda, o embedding é refeito.
"""
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone

from . import config

LOTE = 20                  # pedaços pedidos por chamada ao Haiku
LIMITE_DOC = 200_000       # caracteres da sessão mandados numa chamada; acima disso, janela
VIZINHOS = 8               # na janela, pedaços antes e depois dos que faltam
LOTE_VOYAGE = 64
MAX_CONTEXTO = 800         # caracteres; o pedido é de 50 a 100 tokens
RECUSADOS = config.DADOS / "contextos_recusados.jsonl"   # só local, fora do Git

SISTEMA = (
    "Você situa trechos de uma conversa para um sistema de busca. Responda só com JSON válido, "
    "sem texto antes nem depois. Não acrescente nada que não esteja escrito na conversa."
)
SISTEMA_JUIZ = (
    "Você confere se um resumo acrescenta informação que não está na conversa original. "
    "É rigoroso: na dúvida, recusa. Responda só com JSON válido."
)

# Palavras que podem abrir frase com maiúscula sem ser nome de nada.
_COMUNS = set("""
trecho trechos continuacao conversa antes aqui depois em no na nos nas o a os as um uma uns umas
este esta isto neste nesta nesse nessa ao aos apos primeiro primeira ultimo ultima unico unica
inicio fim resposta pergunta pedido sessao mensagem discussao sequencia decisao entao com sobre
para por de do da dos das ja ainda segue retomada parte final abertura nele nela igor claude
agente assistente usuario mais e ou que quando onde como seguindo retomando volta
""".split())
_SUPOSICAO = re.compile(r"\b(provavel\w*|possivelmente|talvez|aparentemente|presumivel\w*|"
                        r"supostamente|parece|parecem|deve ser|devem ser|pode ser que)\b")
_MAIUSCULA = re.compile(r"\b[A-ZÀ-Ý][\wÀ-ÿ]*")


def _sem_acento(t):
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


def _cabecalho(fonte):
    return (f"Título: {fonte.get('titulo') or '(sem título)'}\n"
            f"Data: {(fonte.get('iniciada_em') or '')[:10]}\n"
            f"Pasta: {fonte.get('projeto') or ''}")


def montar_pedido(fonte, todos, alvos, recusas=None):
    """fonte: dict com titulo, projeto, iniciada_em. todos: [{ordem, texto}] em ordem.
    alvos: ordens que precisam de contexto. recusas: {ordem: motivo} da tentativa anterior."""
    doc = _documento(todos, alvos)
    lista = ", ".join(str(o) for o in alvos)
    pedido = (
        f"<conversa>\n{_cabecalho(fonte)}\n\n{doc}\n</conversa>\n\n"
        f"Para cada um destes pedaços da conversa: {lista}\n"
        "escreva um contexto curto (uma ou duas frases, no máximo 80 palavras) que situe o pedaço "
        "dentro da conversa inteira, para melhorar a busca: do que se trata e o que já tinha sido "
        "dito ou decidido antes dele. Escreva em português. Não repita o pedaço.\n"
        "Regras: use só o que está escrito na conversa, no título, na data e na pasta. Não acrescente "
        "nome, projeto, organização, data, número, motivo, intenção nem ligação que a conversa não "
        "diga. Não suponha ('provavelmente', 'talvez'). Não comente o que a conversa não tem. "
        "Não diga o que não aconteceu nem o que não há; não cite o número dos pedaços. "
        "Na dúvida, descreva só o assunto, com as palavras da conversa.\n"
        'Formato: {"<número do pedaço>": "<contexto>", ...}'
    )
    if recusas:
        motivos = "\n".join(f"- pedaço {o}: {m}" for o, m in sorted(recusas.items()))
        pedido += ("\n\nA tentativa anterior foi recusada porque acrescentava informação que não "
                   f"está na conversa:\n{motivos}\nEscreva de novo, mais curto, só com o que está escrito.")
    return pedido


def montar_pedido_juiz(fonte, todos, contextos):
    alvos = sorted(contextos)
    blocos = "\n".join(f'<contexto n="{o}">{contextos[o]}</contexto>' for o in alvos)
    return (
        f"<conversa>\n{_cabecalho(fonte)}\n\n{_documento(todos, alvos)}\n</conversa>\n\n"
        f"<contextos>\n{blocos}\n</contextos>\n\n"
        "Cada contexto acima deveria só resumir o que a conversa diz sobre o pedaço de mesmo número. "
        "Confira cada um, frase por frase, contra a conversa, o título, a data e a pasta. É acréscimo: "
        "nome, projeto, organização, data, número, motivo, intenção, resultado ou ligação que a "
        "conversa não diz; suposição ('provavelmente', 'deve ser'); comentário sobre o que a conversa "
        "não tem. Paráfrase fiel não é acréscimo.\n"
        'Formato: {"<n>": "ok"} quando não há acréscimo, ou {"<n>": "acrescenta: <o trecho>"}.'
    )


def _documento(todos, alvos):
    def fmt(p):
        return f'<pedaco n="{p["ordem"]}">\n{p["texto"]}\n</pedaco>'

    inteiro = "\n".join(fmt(p) for p in todos)
    if len(inteiro) <= LIMITE_DOC:
        return inteiro
    # Sessão longa demais: vão os pedaços em volta dos que faltam, com marca do corte.
    perto = {o for a in alvos for o in range(a - VIZINHOS, a + VIZINHOS + 1)}
    partes, cortou = [], False
    for p in todos:
        if p["ordem"] in perto:
            if cortou:
                partes.append("[... trecho omitido ...]")
            partes.append(fmt(p))
            cortou = False
        else:
            cortou = True
    return "\n".join(partes)[:LIMITE_DOC]


def _json_por_ordem(texto, alvos):
    m = re.search(r"\{.*\}", texto or "", re.S)
    if not m:
        return {}
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return {}
    saida = {}
    for k, v in d.items():
        try:
            o = int(str(k).strip())
        except ValueError:
            continue
        if o in alvos and isinstance(v, str) and v.strip():
            saida[o] = v.strip()
    return saida


def ler_resposta(texto, alvos):
    """JSON do Haiku -> {ordem: contexto}, só com as ordens pedidas e texto não vazio."""
    return {o: v[:MAX_CONTEXTO] for o, v in _json_por_ordem(texto, alvos).items()}


def ler_veredito(texto, alvos):
    """JSON do juiz -> {ordem: None se ok, ou o motivo}. Ordem sem veredito conta como recusa."""
    d = _json_por_ordem(texto, alvos)
    saida = {}
    for o in alvos:
        v = d.get(o)
        if v is None:
            saida[o] = "o juiz não deu veredito"
        elif _sem_acento(v).strip(" .!").startswith("ok") and "acrescenta" not in _sem_acento(v):
            saida[o] = None
        else:
            saida[o] = v[:300]
    return saida


def conferir_contexto(contexto, fonte, todos):
    """Regra mecânica. Devolve a lista do que o contexto traz e a conversa não tem."""
    base = _sem_acento(_cabecalho(fonte) + "\n" + "\n".join(p["texto"] for p in todos))
    palavras = set(re.findall(r"\w+", base))
    numeros = {int(n) for n in re.findall(r"\d+", base) if len(n) < 10}
    problemas = []
    for n in re.findall(r"\d+", contexto):
        if len(n) >= 10 or int(n) not in numeros:
            problemas.append(f"número {n}")
    for m in _SUPOSICAO.finditer(_sem_acento(contexto)):
        if m.group(0) not in base:
            problemas.append(f"suposição '{m.group(0)}'")
    for m in _MAIUSCULA.finditer(contexto):
        nome, n = m.group(0), _sem_acento(m.group(0))
        if n in palavras or n in _COMUNS:
            continue
        antes = contexto[:m.start()].rstrip(" \"'(«“")
        inicio_de_frase = not antes or antes[-1] in ".!?:;\n"
        sigla = sum(c.isupper() for c in nome) >= 2
        # No começo de frase toda palavra tem maiúscula: ali só a sigla é conferida aqui;
        # o resto (um nome abrindo a frase) fica com o juiz.
        if inicio_de_frase and not sigla:
            continue
        problemas.append(f"nome '{nome}'")
    return problemas


def _registrar_recusa(registro, banco_id, fonte_id, ordem, tentativa, motivo, contexto):
    registro({"quando": datetime.now(timezone.utc).isoformat(), "pedaco_id": banco_id,
              "fonte_id": fonte_id, "ordem": ordem, "tentativa": tentativa,
              "motivo": motivo, "contexto_recusado": contexto})


def _gravar_local(item):
    config.DADOS.mkdir(exist_ok=True)
    with RECUSADOS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(item, ensure_ascii=False) + "\n")


def texto_para_embedding(contexto, texto):
    return f"{contexto}\n\n{texto}" if contexto else texto


def _contextos_conferidos(haiku, fonte, todos, alvos, ids, rel, registro):
    """Gera, confere (regra + juiz) e tenta de novo uma vez. Devolve {ordem: contexto ou ''}."""
    aceitos, recusas = {}, None
    pendentes = list(alvos)
    for tentativa in (1, 2):
        rel["chamadas_haiku"] += 1
        gerados = ler_resposta(haiku(SISTEMA, montar_pedido(fonte, todos, pendentes, recusas)), set(pendentes))
        recusas = {}
        for o in pendentes:
            if o not in gerados:
                recusas[o] = "sem resposta"
                continue
            probs = conferir_contexto(gerados[o], fonte, todos)
            if probs:
                recusas[o] = "regra: " + "; ".join(probs)
                rel["recusados_regra"] += 1
                _registrar_recusa(registro, ids[o], fonte["id"], o, tentativa, recusas[o], gerados[o])
        para_juiz = {o: c for o, c in gerados.items() if o in pendentes and o not in recusas}
        if para_juiz:
            rel["chamadas_haiku"] += 1
            veredito = ler_veredito(haiku(SISTEMA_JUIZ, montar_pedido_juiz(fonte, todos, para_juiz)),
                                    set(para_juiz))
            for o, motivo in veredito.items():
                if motivo is None:
                    aceitos[o] = para_juiz[o]
                else:
                    recusas[o] = "juiz: " + motivo
                    rel["recusados_juiz"] += 1
                    _registrar_recusa(registro, ids[o], fonte["id"], o, tentativa, recusas[o], para_juiz[o])
        pendentes = sorted(recusas)
        if not pendentes:
            break
    for o in pendentes:              # recusado duas vezes: fica sem contexto, só o texto
        aceitos[o] = ""
        rel["sem_contexto_final"] += 1
    return aceitos


def enriquecer(banco, haiku=None, voyage=None, fontes=None, seco=False, registro=None):
    """Preenche contexto e embedding dos pedaços do dono do `banco`.

    haiku(sistema, pedido) -> str e voyage(textos, tipo) -> [[float]]: se um deles
    for None, o passo dele é pulado. fontes: lista de fonte_id para restringir
    (os testes usam isso para não tocar nos dados reais). seco: só conta.
    registro: função que recebe cada recusa (padrão: arquivo local).
    Devolve um resumo sem conteúdo.
    """
    registro = registro or _gravar_local
    rel = {"sem_contexto": 0, "contextos": 0, "recusados_regra": 0, "recusados_juiz": 0,
           "sem_contexto_final": 0, "sem_embedding": 0, "embeddings": 0,
           "chamadas_haiku": 0, "caracteres_haiku": 0, "caracteres_voyage": 0}

    pendentes = banco.pedacos_pendentes("contexto", fontes)
    rel["sem_contexto"] = len(pendentes)
    por_fonte = defaultdict(list)
    for p in pendentes:
        por_fonte[p["fonte_id"]].append(p["ordem"])

    for fonte_id, ordens in por_fonte.items():
        fonte = banco.fonte(fonte_id)
        todos = banco.pedacos_completos(fonte_id)
        ids = {p["ordem"]: p["id"] for p in todos}
        ordens = sorted(ordens)
        for i in range(0, len(ordens), LOTE):
            alvos = ordens[i:i + LOTE]
            rel["caracteres_haiku"] += len(montar_pedido(fonte, todos, alvos)) + len(SISTEMA)
            if seco or haiku is None:
                continue
            for o, ctx in _contextos_conferidos(haiku, fonte, todos, alvos, ids, rel, registro).items():
                banco.atualizar_pedaco(ids[o], {"contexto": ctx, "embedding": None})
                if ctx:
                    rel["contextos"] += 1

    # Embedding só depois do contexto (conferido ou vazio): o vetor carrega o contexto junto.
    faltam = [p for p in banco.pedacos_pendentes("embedding", fontes) if p.get("contexto") is not None]
    rel["sem_embedding"] = len(faltam)
    for i in range(0, len(faltam), LOTE_VOYAGE):
        lote = faltam[i:i + LOTE_VOYAGE]
        textos = [texto_para_embedding(p["contexto"], p["texto"]) for p in lote]
        rel["caracteres_voyage"] += sum(len(t) for t in textos)
        if seco or voyage is None:
            continue
        vetores = voyage(textos, "document")
        for p, v in zip(lote, vetores):
            banco.atualizar_pedaco(p["id"], {"embedding": vetor_sql(v)})
            rel["embeddings"] += 1
    return rel


def vetor_sql(v):
    """pgvector aceita o vetor como texto '[x,y,...]' pela API REST."""
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"
