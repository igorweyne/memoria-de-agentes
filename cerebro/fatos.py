"""Fatos: decisão, promessa, tarefa e fato, com as duas linhas do tempo (Zep).

Roda sobre os pedaços já gravados (que já passaram pelo filtro de aluno), com o
login do dono. Para cada fonte, só os pedaços que ainda não foram lidos para
fatos (fontes.fatos_ate).

1. Extrair: o Haiku lê a conversa inteira e devolve os fatos dos pedaços novos,
   cada um apontando o pedaço de onde saiu. Data relativa vira data absoluta a
   partir do início da conversa (t_ref do Zep).
2. Conferir (a memória não acrescenta nada): a mesma regra
   mecânica do contexto (número, sigla, nome e suposição têm de estar na
   conversa) e um juiz que confere cada fato, o tipo e a conta das datas.
   Recusado duas vezes, o fato não entra. Recusas ficam só no computador.
3. Decidir: o fato novo é comparado só com os fatos VIGENTES do mesmo dono e do
   mesmo assunto (mesmo assunto escrito igual ou sentido parecido). Sem
   candidato, entra (ADD). Com candidato, o Haiku escolhe ADD, UPDATE <id> (o
   novo substitui o antigo) ou NOOP (já está registrado).
4. Gravar: UPDATE nunca apaga. O antigo ganha valido_ate (linha do mundo),
   expirado_em (linha do sistema) e substituido_por.
"""
import json
import math
import re
import time
from datetime import date, datetime, timezone

from . import enriquecer as enr

TIPOS = ("decisao", "promessa", "tarefa", "fato")
SITUACOES = ("aberta", "cumprida", "cancelada")
LOTE = 20
MAX_FATOS = 8
SIMILAR = 0.60          # cosseno (voyage-4) para um fato antigo virar candidato
# Acima disto é o mesmo fato escrito de outro jeito: NOOP sem perguntar ao Haiku, mesmo com tipo
# diferente (ele dava ADD a "fato" e "decisão" com o mesmo texto). Medição nos fatos
# reais: o par repetido deu 0,956; o par distinto mais parecido, 0,905. Tarefa e promessa ficam de
# fora: "confirmar a conversa de 25/11" (tarefa) e "a conversa é em 25/11" (fato) deram 0,951.
MESMO_FATO = 0.95
COM_DONO = ("tarefa", "promessa")

SISTEMA = ("Você extrai fatos de uma conversa para a memória de longo prazo. Responda só com JSON "
           "válido. Nunca acrescente nada que a conversa não diga.")
SISTEMA_JUIZ = ("Você confere se fatos extraídos de uma conversa estão ditos nela, sem acréscimo. "
                "É rigoroso: na dúvida, recusa. Responda só com JSON válido.")
SISTEMA_DECISAO = ("Você mantém uma memória de fatos sem duplicata e sem apagar o passado. "
                   "Responda só com JSON válido.")


def _t_ref(fonte):
    return (fonte.get("iniciada_em") or "")[:10] or date.today().isoformat()


def montar_pedido(fonte, todos, alvos, assuntos, recusas=None):
    lista = ", ".join(str(o) for o in alvos)
    usados = "; ".join(sorted(assuntos)[:60]) or "(nenhum ainda)"
    pedido = (
        f"<conversa>\n{enr._cabecalho(fonte)}\n\n{enr._documento(todos, alvos)}\n</conversa>\n\n"
        f"Data de referência: {_t_ref(fonte)} (o dia da conversa).\n"
        f"Leia os pedaços {lista}; o resto da conversa serve só de contexto.\n"
        "Extraia os fatos que valem lembrar daqui a semanas:\n"
        "- decisao: algo que foi decidido;\n"
        "- promessa: alguém se comprometeu a fazer algo para alguém;\n"
        "- tarefa: algo que ficou para fazer;\n"
        "- fato: informação estável sobre pessoa, projeto ou ferramenta.\n"
        "Ignore conversa passageira, explicação técnica e passo a passo.\n"
        "Em reunião, tarefa e promessa de outra pessoa também valem: o texto diz quem vai fazer. "
        "Cada item de 'Próximos passos' (resumo da reunião) é uma tarefa de quem está entre parênteses.\n"
        "Regras:\n"
        "- Só o que está escrito na conversa. Não acrescente nome, motivo, data, número nem ligação.\n"
        "- texto: uma frase, com as palavras da conversa, dizendo quem decidiu, prometeu ou fez.\n"
        "- pessoa: a outra pessoa envolvida (com quem se combinou, a quem se prometeu), escrita como "
        "na conversa; null se não houver. O Igor é o dono da memória: não ponha Igor em pessoa.\n"
        "- Datas, em AAAA-MM-DD: data relativa ('sexta que vem', 'amanhã') se conta a partir da data "
        "de referência; valido_desde é quando o fato passou a valer (padrão: a data de referência); "
        "prazo só se a conversa der um; ano sozinho vira 1º de janeiro; sem data, null.\n"
        f"- assunto: 2 a 6 palavras. Se for o mesmo assunto de um já usado, repita-o igual: {usados}.\n"
        "- situacao: promessa e tarefa começam 'aberta', ou 'cumprida'/'cancelada' se a conversa "
        "disser; decisao e fato: null.\n"
        "- Cada fato uma vez só: o que é o mesmo fato dito de outro jeito, ou partes da mesma decisão, "
        "vira um fato só.\n"
        f"- No máximo {MAX_FATOS} fatos. Sem fato que valha, responda [].\n"
        'Formato: [{"pedaco": n, "tipo": "...", "assunto": "...", "texto": "...", "pessoa": null, '
        '"prazo": null, "valido_desde": "AAAA-MM-DD", "situacao": null}]'
    )
    if recusas:
        motivos = "\n".join(f"- {m}" for m in recusas)
        pedido += ("\n\nNa tentativa anterior estes fatos foram recusados por acrescentar algo que a "
                   f"conversa não diz:\n{motivos}\nExtraia de novo, só com o que está escrito.")
    return pedido


def montar_pedido_juiz(fonte, todos, alvos, fatos):
    linhas = "\n".join(f'<fato n="{i}">{json.dumps(f, ensure_ascii=False)}</fato>' for i, f in enumerate(fatos))
    return (
        f"<conversa>\n{enr._cabecalho(fonte)}\n\n{enr._documento(todos, alvos)}\n</conversa>\n\n"
        f"Data de referência: {_t_ref(fonte)}.\n<fatos>\n{linhas}\n</fatos>\n\n"
        "Os campos: texto diz quem decidiu, prometeu ou fez; pessoa é a OUTRA parte (a quem se prometeu, "
        "com quem se combinou), nunca quem prometeu; o Igor (Igor Weyne) é o dono da memória e não vai em "
        "pessoa; prazo e valido_desde são datas AAAA-MM-DD.\n"
        "Confira cada fato contra a conversa. Recuse se: o texto, o assunto ou a pessoa dizem algo que a "
        "conversa não diz; quem decidiu ou prometeu está trocado; o tipo está errado; a data foi mal "
        "calculada a partir da data de referência ou inventada; é suposição. Paráfrase fiel não é acréscimo.\n"
        'Formato: {"<n>": "ok"} ou {"<n>": "acrescenta: <o problema>"}.'
    )


def montar_pedido_decisao(novos):
    """novos: [(fato_novo, [candidatos])]."""
    blocos = []
    for i, (f, cands) in enumerate(novos):
        c = "\n".join(f"  [{x['id']}] desde {(x.get('valido_desde') or '')[:10]} · {x['tipo']} · "
                      f"{x['assunto']} · {x['texto']}" + (f" · prazo {x['prazo']}" if x.get("prazo") else "")
                      + (f" · {x['situacao']}" if x.get("situacao") else "") for x in cands)
        blocos.append(f'<novo n="{i}">\n{f["tipo"]} · {f["assunto"]} · {f["texto"]}'
                      + (f" · prazo {f['prazo']}" if f.get("prazo") else "")
                      + (f" · {f['situacao']}" if f.get("situacao") else "")
                      + f" · desde {f.get('valido_desde')}\nJá registrados:\n{c}\n</novo>")
    return (
        "\n\n".join(blocos) + "\n\n"
        "Os registrados com id C0, C1... vieram desta mesma conversa, logo antes.\n"
        "Para cada fato novo, compare com os já registrados e escolha:\n"
        "- ADD: é outro fato, os dois valem;\n"
        "- UPDATE <id>: o novo substitui o registrado (a decisão mudou, a promessa foi cumprida ou "
        "cancelada, o prazo mudou);\n"
        "- NOOP: é o mesmo fato, já registrado, mesmo que com outro tipo ou outras palavras.\n"
        'A chave <n> é o número do <novo n="...">. Formato: {"<n>": "ADD"} ou {"<n>": "UPDATE 123"} ou {"<n>": "UPDATE C0"} ou {"<n>": "NOOP"}.'
    )


def _lista_json(texto):
    m = re.search(r"\[.*\]", texto or "", re.S)
    if not m:
        return []
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return []
    return [x for x in d if isinstance(x, dict)]


def _data(valor):
    if not valor:
        return None
    try:
        d = date.fromisoformat(str(valor)[:10])
    except ValueError:
        return "invalida"
    return d.isoformat() if 2000 <= d.year <= date.today().year + 5 else "invalida"


def normalizar(bruto, alvos, fonte):
    """Fato do Haiku -> dict limpo, ou (None, motivo)."""
    try:
        f = {
            "pedaco": int(bruto.get("pedaco")),
            "tipo": str(bruto.get("tipo") or "").strip().lower(),
            "assunto": str(bruto.get("assunto") or "").strip()[:120],
            "texto": str(bruto.get("texto") or "").strip()[:600],
            "pessoa": (str(bruto["pessoa"]).strip()[:80] or None) if bruto.get("pessoa") else None,
            "prazo": _data(bruto.get("prazo")),
            "valido_desde": _data(bruto.get("valido_desde")) or _t_ref(fonte),
            "situacao": (str(bruto.get("situacao")).strip().lower() if bruto.get("situacao") else None),
        }
    except (TypeError, ValueError):
        return None, "formato"
    if f["pedaco"] not in alvos:
        return None, "pedaço fora da lista"
    if f["tipo"] not in TIPOS:
        return None, f"tipo '{f['tipo']}'"
    if not f["assunto"] or not f["texto"]:
        return None, "sem assunto ou texto"
    if "invalida" in (f["prazo"], f["valido_desde"]):
        return None, "data inválida"
    if f["tipo"] in ("promessa", "tarefa"):
        f["situacao"] = f["situacao"] if f["situacao"] in SITUACOES else "aberta"
    else:
        f["situacao"] = None
    if f["pessoa"] and enr._sem_acento(f["pessoa"]).split()[0] == "igor":
        f["pessoa"] = None
    return f, None


def conferir(f, fonte, todos):
    """Regra mecânica sobre o que é texto livre (as datas ficam com o juiz)."""
    alvo = " ".join(x for x in (f["texto"], f["assunto"]) if x)
    probs = enr.conferir_contexto(alvo, fonte, todos)
    if f["pessoa"]:
        base = enr._sem_acento(enr._cabecalho(fonte) + "\n" + "\n".join(p["texto"] for p in todos))
        palavras = set(re.findall(r"\w+", base))
        faltam = [w for w in re.findall(r"\w+", enr._sem_acento(f["pessoa"])) if w not in palavras]
        if faltam:
            probs.append(f"pessoa '{f['pessoa']}'")
    return probs


def _cos(a, b):
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def texto_do_fato(f):
    return f"{f['assunto']}: {f['texto']}" + (f" ({f['pessoa']})" if f.get("pessoa") else "")


def _vetor(v):
    if v is None:
        return None
    return json.loads(v) if isinstance(v, str) else v


def candidatos(f, vetor, vigentes):
    """Fatos vigentes do mesmo assunto (escrito igual) ou de sentido parecido; até 3."""
    alvo = enr._sem_acento(f["assunto"])
    pontos = []
    for x in vigentes:
        if enr._sem_acento(x["assunto"]) == alvo:
            pontos.append((2.0, x))
        elif vetor is not None and x.get("_vetor") is not None:
            s = _cos(vetor, x["_vetor"])
            if s >= SIMILAR:
                pontos.append((s, x))
    pontos.sort(key=lambda t: -t[0])
    return [x for _, x in pontos[:3]]


def ja_registrado(f, vetor, cands):
    """Candidato quase igual ao fato novo, quando nenhum dos dois é tarefa ou promessa."""
    if vetor is None or f["tipo"] in COM_DONO:
        return None
    for x in cands:
        if x.get("_vetor") is not None and x["tipo"] not in COM_DONO and _cos(vetor, x["_vetor"]) >= MESMO_FATO:
            return x
    return None


def _ler_decisoes(texto, n, cands):
    """{i: (ação, id)}. id é int (fato gravado) ou 'C<j>' (fato novo desta conversa, do mesmo lote)."""
    m = re.search(r"\{.*\}", texto or "", re.S)
    try:
        d = json.loads(m.group(0)) if m else {}
    except ValueError:
        d = {}
    # A chave é o n do <novo n="...">; o modelo às vezes põe prefixo ("novo 0", "N0").
    chaves = {}
    for k, v in d.items():
        m3 = re.search(r"(\d+)\s*$", str(k))
        if m3 and int(m3.group(1)) not in chaves:
            chaves[int(m3.group(1))] = v
    saida = {}
    for i in range(n):
        v = str(chaves.get(i, "ADD")).strip().upper()
        ids = {str(x["id"]).upper(): x["id"] for x in cands[i]}
        m2 = re.match(r"UPDATE\s*\[?(C?\d+)", v)
        if m2 and m2.group(1) in ids:
            saida[i] = ("UPDATE", ids[m2.group(1)])
        elif v.startswith("NOOP"):
            saida[i] = ("NOOP", None)
        else:
            saida[i] = ("ADD", None)       # na dúvida, guarda os dois: perder fato é pior
    return saida


def _registrar(registro, fonte_id, tentativa, motivo, fato):
    registro({"quando": datetime.now(timezone.utc).isoformat(), "tipo": "fato", "fonte_id": fonte_id,
              "tentativa": tentativa, "motivo": motivo, "fato_recusado": fato})


def _extrair_conferido(haiku, fonte, todos, alvos, assuntos, rel, registro):
    recusas, aceitos = None, []
    for tentativa in (1, 2):
        rel["chamadas_haiku"] += 1
        brutos = _lista_json(haiku(SISTEMA, montar_pedido(fonte, todos, alvos, assuntos, recusas)))[:MAX_FATOS]
        recusas, candidatos_ok = [], []
        for b in brutos:
            f, motivo = normalizar(b, set(alvos), fonte)
            if f is None:
                recusas.append(f"{b.get('texto', '?')[:80]}: {motivo}")
                rel["fatos_recusados_regra"] += 1
                _registrar(registro, fonte["id"], tentativa, "regra: " + motivo, b)
                continue
            probs = conferir(f, fonte, todos)
            if probs:
                recusas.append(f"{f['texto'][:80]}: " + "; ".join(probs))
                rel["fatos_recusados_regra"] += 1
                _registrar(registro, fonte["id"], tentativa, "regra: " + "; ".join(probs), f)
                continue
            candidatos_ok.append(f)
        if candidatos_ok:
            rel["chamadas_haiku"] += 1
            veredito = enr.ler_veredito(haiku(SISTEMA_JUIZ, montar_pedido_juiz(fonte, todos, alvos, candidatos_ok)),
                                        set(range(len(candidatos_ok))))
            for i, f in enumerate(candidatos_ok):
                if veredito[i] is None:
                    aceitos.append(f)
                else:
                    recusas.append(f"{f['texto'][:80]}: {veredito[i]}")
                    rel["fatos_recusados_juiz"] += 1
                    _registrar(registro, fonte["id"], tentativa, "juiz: " + veredito[i], f)
        if not recusas:
            break
    return aceitos


def extrair_fatos(banco, haiku, voyage=None, fontes=None, registro=None, prazo=None):
    """Lê os pedaços novos de cada fonte do dono e grava os fatos conferidos.

    prazo: time.monotonic() a partir do qual não se começa lote novo (a tarefa agendada
    tem limite de tempo; parar entre lotes deixa fatos_ate certo e não repete nada).
    """
    registro = registro or enr._gravar_local
    rel = {"fontes_lidas": 0, "fatos_add": 0, "fatos_update": 0, "fatos_noop": 0,
           "fatos_recusados_regra": 0, "fatos_recusados_juiz": 0, "chamadas_haiku": 0, "parou_no_prazo": False}
    vigentes = banco.fatos_vigentes()
    for x in vigentes:
        x["_vetor"] = _vetor(x.pop("embedding", None))
    hoje = date.today().isoformat()

    for fonte in banco.fontes_para_fatos(fontes):
        todos = banco.pedacos_completos(fonte["id"])
        novos_alvos = [p["ordem"] for p in todos if p["ordem"] > fonte["fatos_ate"]]
        if not novos_alvos:
            continue
        rel["fontes_lidas"] += 1
        ids = {p["ordem"]: p["id"] for p in todos}
        for i in range(0, len(novos_alvos), LOTE):
            if prazo is not None and time.monotonic() >= prazo:
                rel["parou_no_prazo"] = True
                return rel
            alvos = novos_alvos[i:i + LOTE]
            assuntos = {x["assunto"] for x in vigentes}
            aceitos = sorted(_extrair_conferido(haiku, fonte, todos, alvos, assuntos, rel, registro),
                             key=lambda f: f["pedaco"])
            vetores = voyage([texto_do_fato(f) for f in aceitos], "document") if (voyage and aceitos) else [None] * len(aceitos)
            # Candidatos: os vigentes e os novos que vêm antes neste mesmo lote (C0, C1...).
            pares = []
            for j, (f, v) in enumerate(zip(aceitos, vetores)):
                anteriores = [dict(g, id=f"C{k}", _vetor=w) for k, (g, w) in enumerate(zip(aceitos[:j], vetores[:j]))]
                pares.append((f, v, candidatos(f, v, vigentes + anteriores)))
            decisoes = {j: ("NOOP", None) for j, (f, v, c) in enumerate(pares) if ja_registrado(f, v, c)}
            com_cand = [(j, f, c) for j, (f, v, c) in enumerate(pares) if c and j not in decisoes]
            if com_cand:
                rel["chamadas_haiku"] += 1
                resp = haiku(SISTEMA_DECISAO, montar_pedido_decisao([(f, c) for _, f, c in com_cand]))
                lidas = _ler_decisoes(resp, len(com_cand), [c for _, _, c in com_cand])
                decisoes.update({com_cand[k][0]: lidas[k] for k in lidas})
            gravados = {}                      # "C<j>" -> id do fato gravado
            for j, (f, v, _) in enumerate(pares):
                acao, antigo = decisoes.get(j, ("ADD", None))
                if isinstance(antigo, str):    # aponta um novo do lote
                    antigo = gravados.get(antigo)
                    if antigo is None:         # aquele não foi gravado (NOOP): este entra
                        acao = "ADD"
                if acao == "NOOP":
                    rel["fatos_noop"] += 1
                    continue
                linha = banco.inserir_fato({
                    "fonte_id": fonte["id"], "pedaco_id": ids[f["pedaco"]], "tipo": f["tipo"],
                    "assunto": f["assunto"], "texto": f["texto"], "pessoa": f["pessoa"],
                    "prazo": f["prazo"], "situacao": f["situacao"], "valido_desde": f["valido_desde"],
                    "embedding": enr.vetor_sql(v) if v is not None else None,
                })
                linha["_vetor"] = v
                gravados[f"C{j}"] = linha["id"]
                vigentes.append(linha)
                if acao == "UPDATE":
                    banco.atualizar_fato(antigo, {"valido_ate": f["valido_desde"] or hoje,
                                                  "expirado_em": datetime.now(timezone.utc).isoformat(),
                                                  "substituido_por": linha["id"]})
                    vigentes[:] = [x for x in vigentes if x["id"] != antigo]
                    rel["fatos_update"] += 1
                else:
                    rel["fatos_add"] += 1
            banco.atualizar_fonte(fonte["id"], {"fatos_ate": max(alvos)})
    return rel
