"""Resolução de nomes do Confronto. Apenas CNPJ segue para a consulta pública."""
from __future__ import annotations

import json
import re
from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from threading import Lock
from time import monotonic
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, build_opener

from despesas_auto.util import _dv_cnpj_ok, _dv_cpf_ok

from .carteira import formata_documento


def documento(texto, tamanho):
    digitos = re.sub(r'[^0-9]', '', texto)
    return digitos if len(digitos) == tamanho else ''


def nome_limpo(nome):
    return ' '.join(nome.split())[:200] if isinstance(nome, str) else ''


def buscar_locais(con, empresa, documentos, *, ler_historico):
    nomes = {}
    documentos = sorted(documentos)
    for inicio in range(0, len(documentos), 400):
        lote = documentos[inicio:inicio + 400]
        cnpjs = [doc for doc in lote if len(doc) == 14]
        # O ERP pode ter mais de um cadastro para o mesmo CNPJ.
        if cnpjs:
            marcas = ','.join('?' for _ in cnpjs)
            for codigo, nome in con.execute(
                f"SELECT cnpj,nome FROM empresas WHERE cnpj IN ({marcas}) "
                f"OR substr(cnpj,1,15) IN ({marcas}) ORDER BY ativa DESC,length(cnpj),cnpj",
                cnpjs + [doc + '#' for doc in cnpjs],
            ):
                if nome_limpo(nome):
                    nomes.setdefault(codigo.split('#', 1)[0], nome_limpo(nome))
        faltantes = [doc for doc in lote if doc not in nomes]
        if ler_historico and faltantes:
            marcas = ','.join('?' for _ in faltantes)
            for doc, nome in con.execute(
                f"SELECT documento,nome FROM nf_vinculos WHERE empresa=? AND documento IN ({marcas})",
                [empresa, *faltantes],
            ):
                if nome_limpo(nome):
                    nomes.setdefault(doc, nome_limpo(nome))
            faltantes = [doc for doc in faltantes if doc not in nomes]
            if not faltantes:
                continue
            marcas = ','.join('?' for _ in faltantes)
            for doc, nome in con.execute(
                f"SELECT linha.documento, linha.fornecedor FROM nf_linhas linha "
                f"JOIN nf_lotes lote ON lote.id=linha.lote_id WHERE lote.empresa=? "
                f"AND linha.documento IN ({marcas}) AND linha.origem='XML' "
                "AND linha.excluida=0 AND linha.proc='PRONTA' "
                "AND trim(coalesce(linha.fornecedor,''))<>'' ORDER BY linha.id DESC",
                [empresa, *faltantes],
            ):
                if nome_limpo(nome):
                    nomes.setdefault(doc, nome_limpo(nome))
    return nomes


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def consulta_cnpj_ws(cnpj):
    # Destino fixo e resposta limitada. Guarda apenas a razão social.
    with build_opener(SemRedirecionamento()).open(
        'https://publica.cnpj.ws/cnpj/' + cnpj, timeout=2,
    ) as resposta:
        bruto = resposta.read(512 * 1024 + 1)
    if len(bruto) > 512 * 1024:
        return ''
    dados = json.loads(bruto)
    estabelecimento = dados.get('estabelecimento') if isinstance(dados, dict) else None
    if isinstance(estabelecimento, dict) and estabelecimento.get('cnpj') == cnpj:
        return nome_limpo(dados.get('razao_social'))
    return ''


class CacheCnpj:
    """Cache público limitado por processo, independente dos dados do SPED."""

    def __init__(self, consulta=consulta_cnpj_ws):
        self.consulta = consulta
        self.cache = OrderedDict()
        self.rodadas = deque()
        self.trava = Lock()
        self.fila = Lock()

    def _consultar(self, cnpj):
        duracao = 300
        try:
            nome = self.consulta(cnpj)
            if nome:
                duracao = 7 * 86400
        except HTTPError as exc:
            nome = ''
            if exc.code == 404:
                duracao = 86400
        except (HTTPException, OSError, ValueError):
            nome = ''
        with self.trava:
            self.cache[cnpj] = (monotonic() + duracao, nome)
            if len(self.cache) > 4096:
                self.cache.popitem(last=False)
        return cnpj, nome

    def buscar(self, documentos):
        nomes, faltantes = {}, []
        with self.trava:
            for cnpj in sorted(documentos):
                if not re.fullmatch(r'[0-9]{14}', cnpj) or not _dv_cnpj_ok(cnpj):
                    continue
                if cnpj.startswith('000') and _dv_cpf_ok(cnpj[3:]):
                    continue
                validade, nome = self.cache.get(cnpj, (0, ''))
                if validade > monotonic():
                    if nome:
                        nomes[cnpj] = nome
                else:
                    faltantes.append(cnpj)
        # A API pública permite três requisições por minuto por IP.
        if faltantes and self.fila.acquire(blocking=False):
            try:
                with self.trava:
                    novos = []
                    for cnpj in faltantes:
                        validade, nome = self.cache.get(cnpj, (0, ''))
                        if validade <= monotonic():
                            novos.append(cnpj)
                        elif nome:
                            nomes[cnpj] = nome
                    agora = monotonic()
                    while self.rodadas and agora - self.rodadas[0] >= 61:
                        self.rodadas.popleft()
                    novos = novos[:3 - len(self.rodadas)]
                    self.rodadas.extend([agora] * len(novos))
                if novos:
                    with ThreadPoolExecutor(max_workers=3) as pool:
                        nomes.update((doc, nome) for doc, nome in pool.map(self._consultar, novos) if nome)
            finally:
                self.fila.release()
        return nomes


def completar(resultados, cadastro, empresa, buscar_local=None, buscar_publico=None):
    faltantes = set()
    for linha in resultados:
        doc = linha['documento_participante']
        if not linha['participante']:
            nomes = cadastro.get(doc, ())
            if len(nomes) == 1:
                linha['participante'] = next(iter(nomes))
                linha['referencia_participante'] += ' · Nome do 0150'
            elif doc:
                faltantes.add(doc)

    locais = buscar_local(empresa, faltantes) if buscar_local and faltantes else {}
    pendentes = {doc for doc in faltantes - locais.keys() if len(doc) == 14}
    publicos = buscar_publico(pendentes) if buscar_publico and pendentes else {}
    for linha in resultados:
        doc = linha['documento_participante']
        linha['documento_formatado'] = formata_documento(doc) if doc else 'Documento não informado'
        if linha['participante']:
            continue
        if doc in locais:
            linha['participante'] = locais[doc]
            linha['referencia_participante'] += ' · Cadastro local'
        elif doc in publicos:
            linha['participante'] = publicos[doc]
            linha['referencia_participante'] += ' · Consulta pública de CNPJ'
        else:
            linha['participante'] = 'Nome não localizado' if doc else 'Participante não identificado'
