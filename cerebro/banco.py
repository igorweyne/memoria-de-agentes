"""Conversa com o Supabase pela API REST, sempre com o login de uma identidade.

Nunca usa a chave de serviço: toda gravação passa pelo RLS como o dono.
Só biblioteca padrão. Não imprime senha, chave nem token.
"""
import json
import urllib.error
import urllib.parse
import urllib.request

from . import config


class ErroBanco(Exception):
    pass


class Banco:
    def __init__(self, identidade, env=None):
        """identidade: 'igor' ou 'agente'."""
        self.env = env or config.ler_env()
        self.url = self.env["SUPABASE_URL"].rstrip("/")
        self.chave = self.env["SUPABASE_ANON_KEY"]
        if self.chave.startswith("sb_secret") or "service_role" in self.chave:
            raise ErroBanco("a chave do .env é a secreta; o worker só usa a publishable")
        self.identidade = identidade
        self.token, self.usuario = self._entrar()

    def _pedir(self, metodo, caminho, corpo=None, token=True, extra=None):
        try:
            return self._pedir_uma_vez(metodo, caminho, corpo, token, extra)
        except ErroBanco as e:
            # O token vence em uma hora; o conector fica aberto mais que isso.
            if token and "HTTP 401" in str(e):
                self.token, self.usuario = self._entrar()
                return self._pedir_uma_vez(metodo, caminho, corpo, token, extra)
            raise

    def _pedir_uma_vez(self, metodo, caminho, corpo=None, token=True, extra=None):
        cab = {"apikey": self.chave, "Content-Type": "application/json"}
        if token:
            cab["Authorization"] = f"Bearer {self.token}"
        cab.update(extra or {})
        dados = json.dumps(corpo).encode() if corpo is not None else None
        req = urllib.request.Request(self.url + caminho, data=dados, headers=cab, method=metodo)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                texto = r.read().decode()
                return json.loads(texto) if texto else None
        except urllib.error.HTTPError as e:
            raise ErroBanco(f"{metodo} {caminho.split('?')[0]}: HTTP {e.code} {e.read().decode()[:300]}")

    def _entrar(self):
        nome = self.identidade.upper()
        r = self._pedir("POST", "/auth/v1/token?grant_type=password", {
            "email": self.env[f"CEREBRO_{nome}_EMAIL"],
            "password": self.env[f"CEREBRO_{nome}_SENHA"],
        }, token=False)
        return r["access_token"], r["user"]["id"]

    # Fontes ------------------------------------------------------------------

    def gravar_fonte(self, dados):
        """Cria ou atualiza a fonte pela chave (origem, id_externo). Devolve a linha."""
        r = self._pedir(
            "POST", "/rest/v1/fontes?on_conflict=origem,id_externo", dados,
            extra={"Prefer": "resolution=merge-duplicates,return=representation"},
        )
        return r[0]

    def apagar_fonte(self, origem, id_externo):
        q = urllib.parse.urlencode({"origem": f"eq.{origem}", "id_externo": f"eq.{id_externo}"})
        self._pedir("DELETE", f"/rest/v1/fontes?{q}")

    # Pedaços -----------------------------------------------------------------

    def pedacos_da_fonte(self, fonte_id):
        """{ordem: texto} dos pedaços já gravados."""
        r = self._pedir("GET", f"/rest/v1/pedacos?select=ordem,texto&fonte_id=eq.{fonte_id}")
        return {p["ordem"]: p["texto"] for p in r}

    def gravar_pedacos(self, linhas):
        """Cria ou atualiza pelo par (fonte_id, ordem)."""
        if linhas:
            self._pedir("POST", "/rest/v1/pedacos?on_conflict=fonte_id,ordem", linhas,
                        extra={"Prefer": "resolution=merge-duplicates,return=minimal"})

    def apagar_pedacos_a_partir(self, fonte_id, ordem):
        self._pedir("DELETE", f"/rest/v1/pedacos?fonte_id=eq.{fonte_id}&ordem=gte.{ordem}")

    # Enriquecimento -----------------------------------------------------------

    def pedacos_pendentes(self, campo, fontes=None):
        """Pedaços DESTA identidade com `campo` ('contexto' ou 'embedding') vazio."""
        assert campo in ("contexto", "embedding")
        q = (f"/rest/v1/pedacos?select=id,fonte_id,ordem,texto,contexto"
             f"&dono=eq.{self.usuario}&{campo}=is.null&order=fonte_id,ordem")
        if fontes is not None:
            if not fontes:
                return []
            q += "&fonte_id=in.(" + ",".join(fontes) + ")"
        return self._pedir("GET", q)

    def fonte(self, fonte_id, com_texto=False):
        campos = "id,origem,id_externo,titulo,projeto,iniciada_em,terminada_em,link_original,dono,visibilidade"
        if com_texto:
            campos += ",texto"
        r = self._pedir("GET", f"/rest/v1/fontes?select={campos}&id=eq.{fonte_id}")
        return r[0] if r else None

    def pedacos_completos(self, fonte_id):
        return self._pedir("GET", f"/rest/v1/pedacos?select=id,ordem,texto,contexto"
                                  f"&fonte_id=eq.{fonte_id}&order=ordem")

    def atualizar_pedaco(self, pedaco_id, campos):
        self._pedir("PATCH", f"/rest/v1/pedacos?id=eq.{int(pedaco_id)}", campos,
                    extra={"Prefer": "return=minimal"})

    # Fatos ------------------------------------------------------------------------

    def fontes_para_fatos(self, fontes=None):
        """Fontes DESTA identidade, com até onde os fatos já foram lidos."""
        q = (f"/rest/v1/fontes?select=id,titulo,projeto,iniciada_em,fatos_ate"
             f"&dono=eq.{self.usuario}&order=iniciada_em.asc.nullsfirst")
        if fontes is not None:
            if not fontes:
                return []
            q += "&id=in.(" + ",".join(fontes) + ")"
        return self._pedir("GET", q)

    def atualizar_fonte(self, fonte_id, campos):
        self._pedir("PATCH", f"/rest/v1/fontes?id=eq.{fonte_id}", campos,
                    extra={"Prefer": "return=minimal"})

    def fatos_vigentes(self):
        """Fatos DESTA identidade que ainda valem (nem fechados nem expirados)."""
        return self._pedir("GET", "/rest/v1/fatos?select=id,tipo,assunto,texto,pessoa,prazo,situacao,"
                                  f"valido_desde,embedding&dono=eq.{self.usuario}"
                                  "&valido_ate=is.null&expirado_em=is.null&order=id")

    def inserir_fato(self, dados):
        r = self._pedir("POST", "/rest/v1/fatos?select=id,tipo,assunto,texto,pessoa,prazo,situacao,valido_desde",
                        dados, extra={"Prefer": "return=representation"})
        return r[0]

    def atualizar_fato(self, fato_id, campos):
        self._pedir("PATCH", f"/rest/v1/fatos?id=eq.{int(fato_id)}", campos,
                    extra={"Prefer": "return=minimal"})

    # Busca ------------------------------------------------------------------------

    def buscar(self, pergunta, vetor=None, quantos=10, sentido_minimo=0.0):
        """buscar_hibrido com o login desta identidade (RLS vale). Sem vetor, só por palavra.
        sentido_minimo: similaridade mínima para o lado "sentido" contar (migração 0003)."""
        return self._pedir("POST", "/rest/v1/rpc/buscar_hibrido", {
            "pergunta": pergunta, "pergunta_vetor": vetor, "quantos": quantos,
            "sentido_minimo": sentido_minimo,
        })
