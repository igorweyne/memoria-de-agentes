"""Reuniões do Wispr Flow, só da pasta "Cérebro" (lista branca).

O worker não fala com o Wispr Flow: ele só existe como conector dentro do Claude.
A tarefa agendada "Cérebro: importar reuniões" lê a pasta pelo conector e deixa
cada reunião nova em dados/reunioes/<id>.json:

  {"id": "...", "titulo": "...", "inicio": "ISO", "fim": "ISO",
   "pastas": ["Cérebro"], "participantes": ["..."], "link": "...",
   "notas": "...", "resumo": "...",
   "transcricao": "Fulano: ...\\nIgor Weyne: ..."}

O Wispr Flow nem sempre sabe quem falou ("Speaker 1", "Speaker 2"). Uma linha nas
notas da reunião, escrita pelo Igor, dá os nomes:  falantes: Speaker 2 = Igor, Speaker 3 = Marina
Os rótulos são trocados na transcrição e no resumo antes de gravar. Os "Próximos passos"
do resumo do Wispr Flow entram como último bloco da fonte, marcados como resumo, para o
extrator de fatos achar as tarefas.

Aqui, para cada arquivo: lista branca de novo (pasta Cérebro) -> FILTRO DE ALUNO
(o mesmo das sessões) -> cortar em blocos de fala -> gravar com o login do Igor.
O arquivo é apagado depois (gravado ou barrado): a cópia bruta não fica no disco.
dados/reunioes/vistas.json guarda os IDs já tratados, para a tarefa não exportar de novo.
"""
import json
import re
from datetime import datetime, timezone

from . import config, filtro, sensivel
from .pedacos import MAX_CARACTERES
from .transcricao import Sessao, Troca

PASTA = config.DADOS / "reunioes"
VISTAS = PASTA / "vistas.json"
PASTA_WISPR = "cérebro"
_FALANTES = re.compile(r"^\W*falantes?\s*:\s*(.+)$", re.I | re.M)
_PAR = re.compile(r"(speaker\s*\d+)\s*=\s*([^,;\n]+)", re.I)
_ROTULO = re.compile(r"\bspeaker\s*(\d+)\b", re.I)
_PASSOS = re.compile(r"^\s*#+\s*(pr[oó]xim[oa]s?\s+passos|next\s+steps|action\s+items|encaminhamentos)\b.*$",
                     re.I | re.M)
CABECALHO_PASSOS = "Próximos passos (resumo do Wispr Flow, não é fala literal):"


def _vistas():
    try:
        return json.loads(VISTAS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _marcar(vistas, rid, situacao):
    vistas[rid] = {"situacao": situacao, "quando": datetime.now(timezone.utc).isoformat()}
    PASTA.mkdir(parents=True, exist_ok=True)
    tmp = VISTAS.with_suffix(".tmp")
    tmp.write_text(json.dumps(vistas, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(VISTAS)


def falantes(notas):
    """{"1": "Marina", "2": "Igor"} a partir da linha 'falantes: Speaker 2 = Igor, ...' das notas."""
    mapa = {}
    for linha in _FALANTES.findall(notas or ""):
        for rotulo, nome in _PAR.findall(linha):
            nome = nome.strip(" .*_`")
            if nome:
                mapa[re.sub(r"\D", "", rotulo)] = nome
    return mapa


def nomear(texto, mapa):
    """Troca 'Speaker N' pelo nome, onde houver nome para N."""
    if not mapa:
        return texto or ""
    return _ROTULO.sub(lambda m: mapa.get(m.group(1), m.group(0)), texto or "")


def proximos_passos(resumo):
    """Os itens da seção de próximos passos do resumo do Wispr Flow."""
    m = _PASSOS.search(resumo or "")
    if not m:
        return []
    itens = []
    for linha in resumo[m.end():].split("\n"):
        l = linha.strip()
        if l.startswith("#"):
            break
        if l[:1] in "-*•" and l[1:].strip():
            itens.append(l[1:].strip())
    return itens


def cortar(transcricao, limite=MAX_CARACTERES):
    """Blocos de fala seguidos, até `limite` caracteres; fala longa demais é cortada seca."""
    linhas = [l.strip() for l in transcricao.replace("\r", "").split("\n") if l.strip()]
    pedacos, atual = [], ""
    for linha in linhas:
        while len(linha) > limite:
            if atual:
                pedacos.append(atual)
                atual = ""
            pedacos.append(linha[:limite])
            linha = linha[limite:]
        candidato = f"{atual}\n{linha}" if atual else linha
        if len(candidato) > limite:
            pedacos.append(atual)
            atual = linha
        else:
            atual = candidato
    if atual:
        pedacos.append(atual)
    return pedacos


def como_sessao(r):
    """A reunião no formato que o filtro de aluno lê."""
    return Sessao(session_id=r["id"], cwd="", titulo=r.get("titulo") or "",
                  inicio=r.get("inicio") or "", fim=r.get("fim") or "",
                  trocas=[Troca(usuario=f"{r.get('titulo') or ''}\n{r.get('transcricao') or ''}\n"
                                        f"{r.get('resumo') or ''}")])


def avaliar(r):
    """(pode, motivos): lista branca da pasta e o filtro de aluno."""
    motivos = []
    if not any(p.strip().lower() == PASTA_WISPR for p in r.get("pastas") or []):
        motivos.append("fora da pasta Cérebro")
    pode, m = filtro.avaliar(como_sessao(r))
    return (not motivos and pode, motivos + m)


def processar(arquivo, banco, vistas, barradas):
    r = json.loads(arquivo.read_text(encoding="utf-8"))
    rid = str(r["id"])
    rel = {"reuniao": rid[:8]}
    if not (r.get("transcricao") or "").strip():
        rel["situacao"] = "vazia"
        _marcar(vistas, rid, "vazia")
        arquivo.unlink()
        return rel
    pode, motivos = avaliar(r)
    if not pode:
        rel.update(situacao="barrada", motivos=motivos)
        with barradas.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"quando": datetime.now(timezone.utc).isoformat(), "reuniao": rid,
                                "motivos": motivos}, ensure_ascii=False) + "\n")
        _marcar(vistas, rid, "barrada")
        arquivo.unlink()
        return rel

    mapa = falantes(r.get("notas"))
    fala = nomear(r["transcricao"], mapa)
    passos = [nomear(p, mapa) for p in proximos_passos(r.get("resumo"))]
    textos = cortar(fala)
    if passos:
        textos += cortar(CABECALHO_PASSOS + "\n" + "\n".join(f"- {p}" for p in passos))
    # #privado no título ou nas notas, ou dado pessoal sensível na fala (cerebro/sensivel.py).
    privada = ("#privado" in f"{r.get('titulo') or ''} {r.get('notas') or ''}".lower()
               or bool(sensivel.avaliar(fala + "\n" + "\n".join(passos))))
    nomes = list(r.get("participantes") or [])
    nomes += [n for n in mapa.values() if n not in nomes]
    participantes = ", ".join(nomes)
    fonte = banco.gravar_fonte({
        "origem": "reuniao",
        "id_externo": rid,
        "visibilidade": "privado" if privada else "compartilhado",
        "iniciada_em": r.get("inicio") or None,
        "terminada_em": r.get("fim") or None,
        "projeto": "Wispr Flow · Cérebro" + (f" · {participantes}" if participantes else ""),
        "titulo": r.get("titulo") or None,
        "texto": "\n\n".join(textos),
        "link_original": r.get("link") or None,
        "turnos_processados": len(textos),
    })
    antigos = banco.pedacos_da_fonte(fonte["id"])
    novos = [{"fonte_id": fonte["id"], "ordem": i, "texto": t, "contexto": None, "embedding": None}
             for i, t in enumerate(textos) if antigos.get(i) != t]
    banco.gravar_pedacos(novos)
    if len(antigos) > len(textos):
        banco.apagar_pedacos_a_partir(fonte["id"], len(textos))
    rel.update(situacao="gravada", pedacos=len(textos), privada=privada, passos=len(passos))
    if _ROTULO.search(fala):
        rel["sem_nomes"] = "falta a linha 'falantes: Speaker N = Nome' nas notas"
    _marcar(vistas, rid, "gravada")
    arquivo.unlink()
    return rel


def importar(banco, barradas):
    vistas = _vistas()
    saida = []
    for arq in sorted(PASTA.glob("*.json")) if PASTA.exists() else []:
        if arq.name == VISTAS.name:
            continue
        try:
            saida.append(processar(arq, banco, vistas, barradas))
        except (OSError, ValueError, KeyError) as e:
            saida.append({"reuniao": arq.stem[:8], "situacao": "erro", "erro": str(e)[:200]})
    return saida
