"""Worker: leva as sessões do Claude Code para o cérebro, sem IA nesta etapa.

Ordem para cada sessão: ler -> FILTRO DE ALUNO -> cortar -> gravar com o login do dono.
O contexto do Haiku e o embedding da Voyage entram depois, sobre o que já está gravado
(comando `enriquecer`, em cerebro/enriquecer.py).

Comandos:
  python -m cerebro.worker fila              processa as sessões que o hook SessionEnd enfileirou
  python -m cerebro.worker varrer            acha sessões paradas que mudaram desde a última vez
  python -m cerebro.worker sessao ARQ.jsonl  processa uma sessão só
  python -m cerebro.worker reunioes          grava as reuniões que a tarefa do Wispr Flow exportou
  python -m cerebro.worker enriquecer        contexto (Haiku), embedding (Voyage) e fatos do que falta
  python -m cerebro.worker refazer           regrava as sessões já gravadas com o corte atual, sem as
                                             cópias de outras sessões; fonte que mudou refaz os fatos
  python -m cerebro.worker esquecer ID...    apaga do banco as sessões (fonte, pedaços e fatos) e as
                                             recusas locais delas, e marca para nunca mais voltarem
  --seco                                     lê, filtra e conta; não envia nada para fora
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import config, filtro, ia, pedacos, sensivel, transcricao
from .banco import Banco, ErroBanco

ESTADO = config.DADOS / "estado.json"         # session_id -> {mtime, situacao, pedacos}
BARRADAS = config.DADOS / "barradas.jsonl"    # só local: o que o filtro segurou e por quê
# uuid da mensagem que abriu cada troca -> sessão (nome do arquivo) que a gravou. Sessão
# bifurcada ou retomada em arquivo novo copia as mensagens antigas com o mesmo uuid; a
# cópia não é gravada de novo (sem isso, a mesma conversa entrava duas vezes).
DONOS = config.DADOS / "mensagens.json"


def _carregar_estado():
    if ESTADO.exists():
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    return {}


def _salvar_estado(estado):
    config.DADOS.mkdir(exist_ok=True)
    tmp = ESTADO.with_suffix(".tmp")
    tmp.write_text(json.dumps(estado, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(ESTADO)


def _carregar_donos():
    if DONOS.exists():
        return json.loads(DONOS.read_text(encoding="utf-8"))
    return {}


def _salvar_donos(donos):
    config.DADOS.mkdir(exist_ok=True)
    tmp = DONOS.with_suffix(".tmp")
    tmp.write_text(json.dumps(donos), encoding="utf-8")
    tmp.replace(DONOS)


def sem_copias(sessao, sid, donos):
    """Tira as trocas que outra sessão já gravou (mesmo uuid). Devolve quantas saíram."""
    antes = len(sessao.trocas)
    sessao.trocas = [t for t in sessao.trocas if not t.uuid or donos.get(t.uuid, sid) == sid]
    return antes - len(sessao.trocas)


def identidade_da_sessao(sessao):
    cwd = Path(sessao.cwd) if sessao.cwd else None
    try:
        if cwd and cwd.resolve().is_relative_to(config.PASTA_AGENTE.resolve()):
            return "agente"
    except (OSError, ValueError):
        pass
    return "igor"


def _interna(sessao):
    """Sessões do próprio cérebro: chamadas ao Haiku e a tarefa que exporta as reuniões."""
    try:
        if bool(sessao.cwd) and Path(sessao.cwd).resolve().is_relative_to(ia.PASTA_HAIKU.resolve()):
            return True
    except (OSError, ValueError):
        pass
    marca = filtro.normalizar(str(config.DADOS / "reunioes"))
    return any(marca in filtro.normalizar(c) for c in sessao.caminhos_tocados)


def processar(caminho, bancos, estado, seco=False, donos=None):
    """Processa uma sessão. Devolve um dicionário curto com o que aconteceu (sem conteúdo)."""
    caminho = Path(caminho)
    s = transcricao.ler(caminho)
    sid = caminho.stem   # o arquivo é a unidade: sessão retomada pode trazer o ID da sessão de origem dentro
    mtime = caminho.stat().st_mtime
    proprios_donos = donos is None
    donos = _carregar_donos() if donos is None else donos
    copiadas = sem_copias(s, sid, donos)
    rel = {"sessao": sid[:8], "trocas": len(s.trocas)}
    if copiadas:
        rel["copiadas"] = copiadas

    if estado.get(sid, {}).get("situacao") == "esquecida":
        # O Igor pediu para esquecer: nem a sessão retomada volta.
        rel["situacao"] = "esquecida"
        estado[sid]["mtime"] = mtime
        return rel

    if _interna(s):
        # Chamada do próprio worker ao Haiku: não é conversa do Igor.
        rel["situacao"] = "interna"
        estado[sid] = {"mtime": mtime, "situacao": "interna"}
        return rel

    if not s.trocas:
        rel["situacao"] = "vazia"
        if copiadas and not seco and estado.get(sid, {}).get("situacao") == "gravada":
            # Era só cópia de outra sessão já gravada: sai do banco.
            bancos.setdefault(identidade_da_sessao(s), Banco(identidade_da_sessao(s))).apagar_fonte("sessao", sid)
            rel["situacao"] = "vazia (cópia apagada)"
        estado[sid] = {"mtime": mtime, "situacao": "vazia"}
        return rel

    pode, motivos = filtro.avaliar(s)
    if not pode:
        rel.update(situacao="barrada", motivos=motivos)
        if not seco:
            config.DADOS.mkdir(exist_ok=True)
            with BARRADAS.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"quando": datetime.now(timezone.utc).isoformat(),
                                    "session_id": sid, "arquivo": str(caminho),
                                    "motivos": motivos}, ensure_ascii=False) + "\n")
            estado[sid] = {"mtime": mtime, "situacao": "barrada"}
        return rel

    quem = identidade_da_sessao(s)
    perg, resp = ("Igor", "Claude") if quem == "igor" else ("Pedido", "Agente")
    textos = pedacos.cortar(s, perg, resp)
    sensiveis = sensivel.da_sessao(s)
    privada = transcricao.privada(s) or bool(sensiveis)
    rel.update(situacao="enviaria" if seco else "gravada", dono=quem, pedacos=len(textos), privada=privada)
    if sensiveis:
        rel["sensivel"] = [m.split(":")[0] for m in sensiveis]   # só a categoria, nunca o texto
    if seco:
        return rel

    banco = bancos.setdefault(quem, Banco(quem))
    fonte = banco.gravar_fonte({
        "origem": "sessao",
        "id_externo": sid,
        "visibilidade": "privado" if privada else "compartilhado",
        "iniciada_em": s.inicio or None,
        "terminada_em": s.fim or None,
        "projeto": s.cwd,
        "titulo": s.titulo or None,
        "texto": pedacos.texto_limpo(s, perg, resp),
        "link_original": str(caminho),
        "turnos_processados": len(s.trocas),
    })
    # Sessão retomada cresce: só o que mudou ou é novo é regravado, e o que
    # mudou perde contexto e embedding, para serem refeitos.
    antigos = banco.pedacos_da_fonte(fonte["id"])
    novos = [{"fonte_id": fonte["id"], "ordem": i, "texto": t, "contexto": None, "embedding": None}
             for i, t in enumerate(textos) if antigos.get(i) != t]
    banco.gravar_pedacos(novos)
    if len(antigos) > len(textos):
        banco.apagar_pedacos_a_partir(fonte["id"], len(textos))
    rel["regravados"] = len(novos)
    estado[sid] = {"mtime": mtime, "situacao": "gravada", "pedacos": len(textos)}
    for t in s.trocas:
        if t.uuid:
            donos.setdefault(t.uuid, sid)
    if proprios_donos:
        _salvar_donos(donos)
    return rel


def da_fila():
    """Arquivos da fila -> caminhos dos .jsonl. A fila só tem ID e caminho, nunca conteúdo."""
    itens = []
    for arq in sorted(config.FILA.glob("*.json")) if config.FILA.exists() else []:
        try:
            d = json.loads(arq.read_text(encoding="utf-8"))
            itens.append((arq, Path(d["transcript_path"])))
        except (OSError, ValueError, KeyError):
            itens.append((arq, None))
    return itens


def para_varrer(estado):
    """Sessões paradas há MINUTOS_PARADA que mudaram desde a última vez."""
    agora = time.time()
    saida = []
    for arq in config.SESSOES.glob("*/*.jsonl"):
        mt = arq.stat().st_mtime
        if agora - mt < config.MINUTOS_PARADA * 60:
            continue
        visto = estado.get(arq.stem)
        if visto and (visto.get("situacao") == "esquecida" or visto.get("mtime", 0) >= mt):
            continue
        saida.append(arq)
    return sorted(saida, key=lambda a: a.stat().st_mtime)


def esquecer(ids, banco, estado):
    """Apaga sessões do cérebro a pedido do Igor. Os pedaços e fatos caem junto (cascade).

    O .jsonl original no computador não é tocado; a marca "esquecida" no estado impede que
    a varredura ou o hook o tragam de volta. As recusas locais dessas fontes também saem.
    """
    from . import enriquecer as enr
    saida = []
    for sid in ids:
        fontes = banco._pedir("GET", f"/rest/v1/fontes?select=id&origem=eq.sessao&id_externo=eq.{sid}")
        banco.apagar_fonte("sessao", sid)
        estado[sid] = {"mtime": estado.get(sid, {}).get("mtime", 0), "situacao": "esquecida"}
        saida.append({"sessao": sid[:8], "situacao": "esquecida", "fontes": len(fontes)})
        ids_fonte = {f["id"] for f in fontes}
        if ids_fonte and enr.RECUSADOS.exists():
            linhas = enr.RECUSADOS.read_text(encoding="utf-8").splitlines()
            fica = [l for l in linhas if not any(i in l for i in ids_fonte)]
            enr.RECUSADOS.write_text("".join(l + "\n" for l in fica), encoding="utf-8")
    return saida


def refazer(estado, seco=False):
    """Depois de mudar o leitor ou o corte: refaz o dono de cada mensagem (sessões em ordem de
    data, a mais antiga fica com a mensagem copiada) e regrava o que mudou. Fonte que mudou
    perde os fatos e volta a ser lida pela extração (fatos_ate = -1) na próxima rodada."""
    gravadas = [Path(sid) for sid, e in estado.items() if e.get("situacao") == "gravada"]
    arquivos = {a.stem: a for a in config.SESSOES.glob("*/*.jsonl")}
    alvos = sorted((arquivos[s.name] for s in gravadas if s.name in arquivos), key=lambda a: a.stat().st_mtime)
    donos, bancos, saida = {}, {}, []
    for arq in alvos:
        rel = processar(arq, bancos, estado, seco=seco, donos=donos)
        if seco:
            for t in transcricao.ler(arq).trocas:
                if t.uuid:
                    donos.setdefault(t.uuid, arq.stem)
        mudou = rel.get("regravados") or rel.get("copiadas")
        if mudou and not seco and rel.get("situacao") == "gravada":
            banco = bancos[rel["dono"]]
            f = banco._pedir("GET", f"/rest/v1/fontes?select=id&origem=eq.sessao&id_externo=eq.{arq.stem}")
            if f:
                banco._pedir("DELETE", f"/rest/v1/fatos?fonte_id=eq.{f[0]['id']}")
                banco.atualizar_fonte(f[0]["id"], {"fatos_ate": -1})
                rel["fatos"] = "refazer"
        if mudou:
            saida.append(rel)
    if not seco:
        _salvar_donos(donos)
    return saida


def main(argv=None):
    ap = argparse.ArgumentParser(prog="cerebro.worker")
    ap.add_argument("comando", choices=["fila", "varrer", "sessao", "reunioes", "enriquecer", "esquecer", "refazer"])
    ap.add_argument("arquivo", nargs="*")
    ap.add_argument("--seco", action="store_true", help="não envia nada; só lê, filtra e conta")
    ap.add_argument("--minutos", type=float, default=0,
                    help="enriquecer: não começa lote de fatos novo depois deste tempo")
    a = ap.parse_args(argv)

    if a.comando == "enriquecer":
        prazo = time.monotonic() + a.minutos * 60 if a.minutos else None
        return enriquecer(seco=a.seco, prazo=prazo)
    if a.comando == "reunioes":
        from . import reunioes
        if a.seco:
            for arq in sorted(reunioes.PASTA.glob("*.json")) if reunioes.PASTA.exists() else []:
                if arq.name != reunioes.VISTAS.name:
                    r = json.loads(arq.read_text(encoding="utf-8"))
                    pode, motivos = reunioes.avaliar(r)
                    print(json.dumps({"reuniao": str(r["id"])[:8], "pode": pode, "motivos": motivos},
                                     ensure_ascii=False))
            return None
        config.DADOS.mkdir(exist_ok=True)
        try:
            saida = reunioes.importar(Banco("igor"), BARRADAS)
        except ErroBanco as e:
            saida = [{"situacao": "erro", "erro": str(e)[:200]}]
        for rel in saida:
            print(json.dumps(rel, ensure_ascii=False))
        print("RESUMO reuniões:", len(saida))
        return None

    estado = _carregar_estado()
    if a.comando == "refazer":
        for rel in refazer(estado, seco=a.seco):
            print(json.dumps(rel, ensure_ascii=False))
        if not a.seco:
            _salvar_estado(estado)
        return None
    if a.comando == "esquecer":
        for rel in esquecer(a.arquivo, Banco("igor"), estado):
            print(json.dumps(rel, ensure_ascii=False))
        _salvar_estado(estado)
        return None
    bancos = {}
    if a.comando == "sessao":
        alvos = [(None, Path(a.arquivo[0]))]
    elif a.comando == "fila":
        alvos = da_fila()
    else:
        alvos = [(None, p) for p in para_varrer(estado)]

    resumo = {}
    for item_fila, caminho in alvos:
        try:
            if caminho is None or not caminho.exists():
                rel = {"sessao": "?", "situacao": "arquivo sumiu"}
            else:
                rel = processar(caminho, bancos, estado, seco=a.seco)
            if item_fila is not None and not a.seco:
                item_fila.unlink(missing_ok=True)
        except (ErroBanco, OSError) as e:
            rel = {"sessao": caminho.stem[:8] if caminho else "?", "situacao": "erro", "erro": str(e)[:200]}
        resumo[rel["situacao"]] = resumo.get(rel["situacao"], 0) + 1
        print(json.dumps(rel, ensure_ascii=False))
        if not a.seco:
            _salvar_estado(estado)
    print("RESUMO:", json.dumps(resumo, ensure_ascii=False))


TRAVA = config.DADOS / "enriquecer.trava"
VALIDADE_TRAVA = 20 * 60     # trava mais velha que isto é de rodada morta (a tarefa mata aos 10 min)


def _pegar_trava():
    """Uma rodada de enriquecimento por vez: duas juntas leriam a mesma fonte e repetiriam fatos."""
    config.DADOS.mkdir(exist_ok=True)
    if TRAVA.exists() and time.time() - TRAVA.stat().st_mtime < VALIDADE_TRAVA:
        return False
    TRAVA.write_text(str(time.time()), encoding="utf-8")
    return True


def enriquecer(seco=False, identidades=("igor", "agente"), prazo=None):
    if not seco and not _pegar_trava():
        print(json.dumps({"situacao": "outra rodada de enriquecimento em curso; pulei"}, ensure_ascii=False))
        return None
    try:
        return _enriquecer(seco, identidades, prazo)
    finally:
        if not seco:
            TRAVA.unlink(missing_ok=True)


def _enriquecer(seco, identidades, prazo):
    """Contexto, embedding e fatos do que falta, para cada identidade, com o login dela."""
    from . import enriquecer as enr
    try:
        haiku = None if seco else ia.Haiku()
    except ia.ErroIA as e:
        haiku = None
        print(json.dumps({"aviso": str(e)}, ensure_ascii=False))
    try:
        voyage = None if seco else ia.Voyage()
    except ia.ErroIA as e:
        voyage = None
        print(json.dumps({"aviso": str(e)}, ensure_ascii=False))
    for quem in identidades:
        try:
            banco = Banco(quem)
            rel = enr.enriquecer(banco, haiku, voyage, seco=seco)
            rel["identidade"] = quem
            if haiku is not None:
                from . import fatos
                rel["fatos"] = fatos.extrair_fatos(banco, haiku, voyage, prazo=prazo)
        except (ErroBanco, ia.ErroIA, OSError) as e:
            rel = {"identidade": quem, "situacao": "erro", "erro": str(e)[:200]}
        print(json.dumps(rel, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
