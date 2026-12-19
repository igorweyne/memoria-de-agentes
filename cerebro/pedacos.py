"""Corta a sessão em pedaços: uma troca (pergunta e resposta) por pedaço.

Troca longa demais é dividida por parágrafo, para cada pedaço ficar perto de
uma ideia só e abaixo de ~800 tokens (estimativa: 4 caracteres por token).
"""
MAX_CARACTERES = 3200
# Troca sem resposta em texto e curta ("Sim, troca", fala interrompida) não vira pedaço
# sozinha: sem a resposta, não diz nada e aparecia em busca sem relação.
# Vai junto com a troca seguinte.
MIN_SOZINHA = 200


def _dividir(texto, limite):
    """Divide em partes de até `limite` caracteres, preferindo quebrar em parágrafo."""
    if len(texto) <= limite:
        return [texto]
    partes, atual = [], ""
    for paragrafo in texto.split("\n\n"):
        while len(paragrafo) > limite:            # parágrafo gigante: corta seco
            if atual:
                partes.append(atual)
                atual = ""
            partes.append(paragrafo[:limite])
            paragrafo = paragrafo[limite:]
        candidato = (atual + "\n\n" + paragrafo) if atual else paragrafo
        if len(candidato) > limite:
            partes.append(atual)
            atual = paragrafo
        else:
            atual = candidato
    if atual:
        partes.append(atual)
    return [p for p in partes if p.strip()]


def cortar(sessao, quem_pergunta="Igor", quem_responde="Claude"):
    """Devolve a lista de textos dos pedaços, na ordem."""
    pedacos, pendente = [], ""
    for troca in sessao.trocas:
        bloco = ""
        if troca.usuario:
            bloco += f"{quem_pergunta}: {troca.usuario}"
        if troca.claude:
            bloco += ("\n\n" if bloco else "") + f"{quem_responde}: {troca.claude}"
        if not bloco.strip():
            continue
        if pendente:
            bloco = pendente + "\n\n" + bloco
            pendente = ""
        if not troca.claude and len(bloco) < MIN_SOZINHA:
            pendente = bloco
            continue
        pedacos.extend(_dividir(bloco, MAX_CARACTERES))
    if pendente:                       # sobra no fim: junta ao último, ou fica só se for tudo
        if pedacos and len(pedacos[-1]) + len(pendente) <= MAX_CARACTERES:
            pedacos[-1] += "\n\n" + pendente
        else:
            pedacos.append(pendente)
    return pedacos


def texto_limpo(sessao, quem_pergunta="Igor", quem_responde="Claude"):
    """A sessão inteira, limpa, para guardar em fontes.texto (o original sem perda)."""
    return "\n\n".join(cortar(sessao, quem_pergunta, quem_responde))
