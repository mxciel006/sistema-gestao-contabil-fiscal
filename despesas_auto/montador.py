"""Montagem da planilha Despesas a partir dos relatórios do ERP (sem planilha de despesas de entrada).

Fonte de cada linha: um lançamento do relatório LANÇAMENTOS com
    DÉBITO  em conta de custo/despesa (grupos 3 e 5 do plano) e
    CRÉDITO em conta de fornecedor, banco ou outra conta a pagar (grupos 1.1.1, 1.1.2, 2.1.3)
Só entram lançamentos de despesa ("REFERENTE A ..."). Ficam de fora: folha/impostos (créditos em
obrigações trabalhistas e tributárias), partidas desdobradas (débito ou crédito = 0), lançamentos da
integração fiscal ("CONFORME NF. Nº", já escriturados nas Entradas) e despesas/receitas financeiras.

Colunas preenchidas e origem:
    Número / NF ........ histórico do lançamento ("NF14/E", "NF. Nº 8207")
    Valor parcela ...... valor do lançamento | Valor total = soma das parcelas do mesmo documento
    Data emissão ....... data do lançamento | Competência = MM/AAAA
    DÉBITO / CRÉDITO ... contas do próprio lançamento
    Razão social / CNPJ  Entradas (mesma NF) > base de conhecimento (conta do fornecedor) > descrição da conta
    Valor bruto ........ valor contábil da NF nas Entradas
    Natureza ........... natureza já usada para o fornecedor + conta (base de conhecimento) - sugestão
    Banco / Data baixa / Data débito / Valor pago / Hist. Baixa ... lançamento de pagamento (D fornecedor / C banco)
    Observação ......... histórico do lançamento no ERP
Demais colunas (Id, Centro de custo, O.S, pedido de compra, aprovação...) ficam em branco: não há fonte.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from openpyxl import load_workbook

from . import util
from .base_conhecimento import BaseConhecimento
from .leitores import ArquivoDespesas, Lancamento, NotaEntrada, _chaves_cabecalho
from .regras import LinhaDespesa
from .seguranca import CONFIG_PADRAO, Pgto, baixar, dec, indexar_pagamentos

_RE_NF_REF = re.compile(r"\bNF\s*([A-Z]{0,4}\s?[\w./-]*\d[\w./-]*)")
_RE_NF_FISCAL = re.compile(r"NF\. N[º°O]\s*(\d+)")


# Grupos de contas excluídos (ex.: despesas/receitas financeiras) agora vêm de base/<CNPJ>/config.json


_RE_NF_CAUDA = re.compile(r"^\s*([A-Z]{0,4}\s?\S*\d\S*)")
_RE_NATUREZA = re.compile(r"(\d{2}(?:\.\d{2}){1,4}\s*-\s*.+?)\s*(?=NF[\s\w]|$)")


def _numero_doc(hist: str) -> str:
    """Nº do documento no histórico: 'NF. Nº 8207' (fiscal) ou o trecho após o último 'NF'
    ('...NF14/E', '...TerceirosNF 28', 'NFFAT 7731', 'NFNS 08781070')."""
    m = _RE_NF_FISCAL.search(hist)
    if m:
        return m.group(1)
    h = hist.upper()
    i = h.rfind("NF")
    if i < 0:
        return ""
    m = _RE_NF_CAUDA.match(h[i + 2:])
    return m.group(1).strip() if m else ""


def _moeda_br(v: float) -> str:
    """1234.5 -> '1.234,50' (só o número; nunca aplicar a troca de separadores em texto com nomes)."""
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _natureza_no_historico(hist: str) -> str:
    """Natureza escrita no próprio histórico (ex.: '... 03.05.09 - Serviço de Instaladores TerceirosNF 28')."""
    m = _RE_NATUREZA.search(hist)
    return m.group(1).strip() if m else ""


def _eh_resultado(base: BaseConhecimento, conta: int) -> bool:
    cl = base.classificacao(conta)
    if cl:
        return cl[:1] in ("3", "5")
    desc = base.extra.get(conta, ("", ""))[0]
    return bool(desc)  # conta fora do balancete com descrição de despesa vinda do histórico "REFERENTE A <despesa> NF"


def _eh_credito_valido(base: BaseConhecimento, conta: int) -> bool:
    cl = base.classificacao(conta)
    if not cl:
        return conta in base.extra  # fornecedor novo, ausente no balancete
    return cl.startswith(("2.1.3", "1.1.1", "1.1.2"))


def _reverso_fornecedor(base: BaseConhecimento) -> Dict[int, Tuple[str, str]]:
    """conta -> (cnpj, nome) quando a conta pertence a um único fornecedor na base."""
    por_conta: Dict[int, set] = defaultdict(set)
    nomes: Dict[Tuple[int, str], str] = {}
    for e in base.evid.values():
        if e.tipo == "FORN" and e.cnpj:
            por_conta[e.conta].add(e.cnpj)
            nomes[(e.conta, e.cnpj)] = e.nome
    for chave, (conta, nome) in base.forn_manual.items():
        if not chave.startswith("NOME:"):
            por_conta[conta].add(chave)
            nomes[(conta, chave)] = nome
    diretos = {b["conta"] for b in base.bancos.values() if b["direto"]}
    # conta de banco só identifica o fornecedor quando é banco de crédito direto (ex.: cartão benefício)
    return {c: (next(iter(s)), nomes[(c, next(iter(s)))]) for c, s in por_conta.items()
            if len(s) == 1 and (not base.eh_banco(c) or c in diretos)}


def _natureza_sugerida(base: BaseConhecimento, cnpj: str, debito: int) -> str:
    cont_forn, cont_geral = Counter(), Counter()
    for e in base.evid.values():
        if e.tipo == "NAT" and e.conta == debito and e.nome:
            cont_geral[e.nome] += 1
            if cnpj and e.cnpj == cnpj:
                cont_forn[e.nome] += 1
    for (ch, doc), conta in base.nat_manual.items():
        if conta == debito:
            cont_geral[ch] += 1
    alvo = cont_forn or cont_geral
    return alvo.most_common(1)[0][0] if alvo else ""


def montar(base: BaseConhecimento, lancs: List[Lancamento], notas: List[NotaEntrada], comp: str,
           modelo: Path, cfg: Optional[dict] = None) -> Tuple[List[LinhaDespesa], Dict[str, float]]:
    mes, ano = (int(x) for x in comp.split("/"))
    wb = load_workbook(modelo, read_only=True)
    cab = [c.value for c in next(wb.worksheets[0].iter_rows(min_row=1, max_row=1))]
    wb.close()
    ncol = max(i + 1 for i, v in enumerate(cab) if v not in (None, ""))
    cab = cab[:ncol]
    chaves = _chaves_cabecalho(cab)
    arq = ArquivoDespesas(Path(f"Lancamentos_{comp.replace('/', '-')}"), "ERP", [str(c) for c in cab], chaves, [], 2)

    reverso = _reverso_fornecedor(base)
    bancos = {b["conta"]: b["nome"] for b in base.bancos.values() if b["conta"]}
    ent = defaultdict(list)
    for n in notas:
        ent[n.nota].append(n)

    cfg = {**CONFIG_PADRAO, **(cfg or {})}
    prefixo = cfg["prefixo_historico_despesa"].upper()
    grupos_excl = tuple(cfg["grupos_excluidos"])
    tol = dec(cfg["tolerancia_valor"])
    do_mes = [l for l in lancs if l.data.month == mes and l.data.year == ano]
    despesas = [l for l in do_mes if l.debito and l.credito and _eh_resultado(base, l.debito)
                and _eh_credito_valido(base, l.credito)
                and l.historico.upper().startswith(prefixo)          # despesa lançada (não integração fiscal)
                and not (grupos_excl and base.classificacao(l.debito).startswith(grupos_excl))]
    pagamentos = [l for l in lancs if l.debito and l.credito and base.eh_banco(l.credito) and not base.eh_banco(l.debito)
                  and l.historico.upper().startswith(prefixo)]
    idx_pag = indexar_pagamentos(Pgto(x.debito, x.credito, dec(x.valor), x.data, historico=x.historico)
                                 for x in pagamentos)
    soma_doc = Counter()
    docs_conta: Dict[int, set] = defaultdict(set)
    for l in despesas:
        soma_doc[(l.credito, _numero_doc(l.historico))] += l.valor
        docs_conta[l.credito].add(util.numero_nf(_numero_doc(l.historico)))

    linhas: List[LinhaDespesa] = []
    for l in sorted(despesas, key=lambda x: (base.descricao(x.credito), x.data, x.linha)):
        numero = _numero_doc(l.historico)
        nf = util.numero_nf(numero)
        cnpj, nome, vbruto = "", "", None
        cand = [n for n in ent.get(nf, [])] if nf else []
        if cand:
            # NF das Entradas: confirma pelo fornecedor da conta, quando houver mais de uma nota com o mesmo número
            if len({n.cnpj for n in cand}) > 1:
                desc = base.descricao(l.credito)
                cand = sorted(cand, key=lambda n: util.similaridade_razao(n.fornecedor, desc), reverse=True)[:1]
            cnpj, nome = cand[0].cnpj, cand[0].fornecedor
            vbruto = round(sum(n.valor_contabil for n in ent[nf] if n.cnpj == cnpj), 2)
        if not cnpj and l.credito in reverso:
            cnpj, nome = reverso[l.credito]
        if not nome and base.eh_fornecedor(l.credito):
            nome = base.descricao(l.credito)
        if not nome and l.credito in base.extra and base.extra[l.credito][0]:
            nome = base.extra[l.credito][0]
        natureza = _natureza_no_historico(l.historico) or _natureza_sugerida(base, cnpj, l.debito)
        banco = bancos.get(l.credito, "") if base.eh_banco(l.credito) else ""
        # pagamento: D = conta do fornecedor, C = banco, data >= emissão, mesmo valor
        pag = None
        if not base.eh_banco(l.credito):
            pag = baixar(idx_pag, l.credito, l.data, dec(l.valor), dec(soma_doc[(l.credito, numero)]), tol, nf,
                         docs_conta[l.credito])
        alerta_pag = ""
        valor_pago = l.valor
        if pag and abs(pag.valor - dec(l.valor)) > tol and abs(pag.valor - dec(soma_doc[(l.credito, numero)])) > tol:
            # casado pelo nº do documento no histórico do pagamento: o valor pago é o do ERP (juros/desconto/parcial)
            valor_pago = float(pag.valor)
            alerta_pag = (f"Pagamento localizado pelo nº do documento com valor diferente: pago R$ {pag.valor:,.2f} "
                          f"x parcela R$ {l.valor:,.2f} (juros, desconto ou pagamento parcial) - conferir")
        vals = {
            "NUMERO": numero, "VALOR PARCELA": l.valor,
            "VALOR TOTAL": round(soma_doc[(l.credito, numero)], 2) if numero else l.valor,
            "RAZAO SOCIAL FORNECEDOR": nome, "DEBITO": l.debito, "DATA EMISSAO": l.data, "CREDITO": l.credito,
            "VALOR BRUTO": vbruto, "VALOR BRUTO#2": vbruto, "NATUREZA": natureza, "NATUREZA#2": natureza,
            "COMPETENCIA": comp, "CNPJ CPF FORNECEDOR": cnpj, "NF": nf, "OBSERVACAO": l.historico,
            "BANCO": banco,
        }
        if pag:
            vals.update({"BANCO": bancos.get(pag.credito, base.descricao(pag.credito)), "DATA BAIXA": pag.data,
                         "DATA DEBITO": pag.data, "VALOR PAGO": valor_pago,
                         "HIST BAIXA": f"Fornecedor: {nome} | Titulo: {numero} | Pago em: {pag.data:%d/%m/%Y} | "
                                       f"Valor: R$ {_moeda_br(valor_pago)}"})
        valores = [vals.get(k) for k in chaves]
        arq.linhas.append(valores)
        ln = LinhaDespesa(arq.arquivo.name, l.linha, arq, valores, numero=numero, nf_num=nf, valor=l.valor,
                          razao=nome, cnpj=cnpj, emissao=l.data, natureza=natureza, banco=vals["BANCO"],
                          competencia_erp=comp, deb_orig=l.debito, cred_orig=l.credito)
        ln.debito, ln.credito = l.debito, l.credito
        ln.origem_debito = ln.origem_credito = f"Lançamento do ERP (linha {l.linha})"
        ln.status, ln.destino = "OK", "IMPORTAR"
        if not cnpj:
            ln.alertas.append("CNPJ do fornecedor não encontrado nas Entradas nem na base")
        if not natureza:
            ln.alertas.append("Natureza sem histórico para esta conta - preencher")
        if alerta_pag:
            ln.alertas.append(alerta_pag)
        linhas.append(ln)
    i_baixa = chaves.index("DATA BAIXA") if "DATA BAIXA" in chaves else None
    tot = {"lancamentos_mes": len(do_mes), "despesas": len(linhas), "valor": round(sum(x.valor for x in linhas), 2),
           "com_cnpj": sum(1 for x in linhas if x.cnpj), "com_natureza": sum(1 for x in linhas if x.natureza),
           "com_pagamento": sum(1 for x in linhas if i_baixa is not None and x.valores[i_baixa])}
    return linhas, tot
