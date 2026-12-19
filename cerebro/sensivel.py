"""Dado pessoal sensível: a conversa que o tem fica privada do dono, sem ninguém marcar #privado.

As categorias são as de dado pessoal sensível da LGPD (art. 5º, II): origem racial ou étnica,
convicção religiosa, opinião política, filiação a sindicato ou a organização religiosa,
filosófica ou política, saúde, vida sexual, dado genético ou biométrico.

Regra mecânica por termos, de propósito: erra para o lado de esconder (uma conversa que só
cita o assunto também fica privada), não manda nada para fora e é fácil de auditar. A
visibilidade no banco é por fonte, então a sessão inteira fica privada, não só o trecho.
Origem: com tudo compartilhado por padrão, um dado sensível do dono ficava visível ao agente.
"""
import re

from .filtro import normalizar

# Termos já sem acento e em minúsculas (o texto passa por filtro.normalizar).
CATEGORIAS = {
    "convicção religiosa": [
        r"\breligi(ao|oso|osa)\b", r"\bigreja\b", r"\bcrist(ao|a)\b", r"\bevangelic[oa]\b",
        r"\bcatolic[oa]\b", r"\bespirita\b", r"\bateu\b", r"\bagnostic[oa]\b", r"\bpratico a fe\b",
        r"\bminha fe\b", r"\bfe em deus\b", r"\bnao praticante\b",
    ],
    "saúde": [
        r"\bdiagnosticad[oa] com\b", r"\blaudo medico\b", r"\bdoenca\b", r"\bremedio\b", r"\bmedicament", r"\bpsicolog[oa]\b",
        r"\bpsiquiatr", r"\bterapia\b", r"\bdepressao\b", r"\bansiedade\b", r"\btdah\b",
        r"\bautis", r"\balergi[ac]\b", r"\binternad[oa]\b", r"\bcirurgia\b",
    ],
    "opinião política": [
        r"\bpartido politico\b", r"\bvotei\b", r"\bvou votar\b", r"\bmeu voto\b", r"\bfiliad[oa] a\b",
        r"\bsindicato\b",
    ],
    "vida sexual": [r"\borientacao sexual\b", r"\bvida sexual\b", r"\bhomossexual\b", r"\bbissexual\b"],
    "origem racial ou étnica": [r"\borigem etnica\b", r"\bminha raca\b", r"\bcor da pele\b"],
    "genético ou biométrico": [r"\bgenetic[oa]\b", r"\bbiometri"],
}
_PADROES = {cat: [re.compile(p) for p in ps] for cat, ps in CATEGORIAS.items()}


def avaliar(texto):
    """Lista curta de motivos (categoria: termo); vazia quando nada sensível aparece."""
    t = normalizar(texto)
    motivos = []
    for cat, padroes in _PADROES.items():
        for p in padroes:
            m = p.search(t)
            if m:
                motivos.append(f"{cat}: {m.group(0)}")
                break
    return motivos


def da_sessao(sessao):
    return avaliar("\n".join(f"{t.usuario}\n{t.claude}" for t in sessao.trocas))
