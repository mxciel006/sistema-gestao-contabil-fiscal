"""Geração das saídas: Despesas9 pronta para importação, relatório de conferência e log."""
from __future__ import annotations

import datetime as dt
from copy import copy
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from openpyxl import Workbook, load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import seguranca, util
from .base_conhecimento import BaseConhecimento
from .leitores import _chaves_cabecalho
from .regras import ComparativoFiscal, Inconsistencia, LinhaDespesa

# colunas que devem permanecer TEXTO (zeros à esquerda / códigos)
COLUNAS_TEXTO = {"NUMERO", "CNPJ CPF FORNECEDOR", "NF", "CONTA CONTABIL DA NATUREZA", "CNPJ EMPRESA RECEBIMENTO NF",
                 "CODIGO DE BARRAS", "COMPETENCIA"}
COLUNAS_VALOR = {"VALOR PARCELA", "VALOR TOTAL", "VALOR BRUTO", "VALOR BRUTO#2", "VALOR PAGO", "VALOR DA PARCELA A PAGAR",
                 "VALOR TOTAL A PAGAR", "MULTA", "DESCONTO", "VALOR DACAO"}
COLUNAS_INTEIRO = {"ID", "O S", "PEDIDO DE COMPRA"}
COLUNAS_DATA = {"DATA EMISSAO", "VENCIMENTO NOMINAL", "VENCIMENTO REAL", "VENCIMENTO FLUXO", "DATA BAIXA",
                "DATA DEBITO", "DATA CADASTRO"}

LARANJA = PatternFill("solid", fgColor="FFC000")
AZUL_CAB = PatternFill("solid", fgColor="1F4E78")
CINZA = PatternFill("solid", fgColor="F2F2F2")
VERDE = PatternFill("solid", fgColor="E2EFDA")
AMARELO = PatternFill("solid", fgColor="FFF2CC")
VERMELHO = PatternFill("solid", fgColor="FCE4D6")
FINO = Side(style="thin", color="BFBFBF")
BORDA = Border(left=FINO, right=FINO, top=FINO, bottom=FINO)
FMT_MOEDA = '#,##0.00;[Red]-#,##0.00'


class ErroGravacao(Exception):
    pass


def _salvar(wb, caminho: Path) -> None:
    """Grava com backup do arquivo anterior (_backup\\) e troca atômica; nunca perde o original."""
    try:
        seguranca.salvar_com_backup(lambda tmp: wb.save(tmp), caminho)
    except PermissionError as exc:
        raise ErroGravacao(f"Não foi possível gravar '{Path(caminho).name}': o arquivo está aberto no Excel. "
                           "Feche-o e processe novamente.") from exc


# ============================================================================================
# 1) Despesas9 pronta para importação
# ============================================================================================
def _valor_saida(ln: LinhaDespesa, chave: str):
    if chave == "DEBITO":
        return ln.debito
    if chave == "CREDITO":
        return ln.credito
    i = ln.origem.idx(chave)
    v = ln.valores[i] if i is not None and i < len(ln.valores) else None
    if v == "":
        return None
    if chave == "CNPJ CPF FORNECEDOR":
        return ln.cnpj or (str(v) if v is not None else None)
    if chave in COLUNAS_TEXTO and v is not None:
        return v if isinstance(v, str) else (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v))
    if chave in COLUNAS_DATA and v is not None:
        d = util.to_date(v)
        if isinstance(v, (dt.datetime,)) and (v.hour or v.minute or v.second):
            return v
        if isinstance(v, str) and d is not None and len(v.strip()) > 10:
            try:
                return dt.datetime.strptime(v.strip()[:19], "%d/%m/%Y %H:%M:%S")
            except ValueError:
                return d
        return d if d else v
    if chave in COLUNAS_VALOR and isinstance(v, str):  # origem CSV: "1.234,56" -> 1234.56
        f = util.to_float(v)
        return f if f is not None else v
    if chave in COLUNAS_INTEIRO:
        if isinstance(v, float) and v.is_integer():
            return int(v)
        if isinstance(v, str) and v.strip().isdigit():
            return int(v.strip())
    return v


def gravar_despesas(modelo: Path, linhas: List[LinhaDespesa], destino: Path, marcar_revisao: bool = True,
                    coluna_motivo: bool = False) -> int:
    wb = load_workbook(modelo)
    ws = wb.worksheets[0]
    cab = [c.value for c in ws[1]]
    ncol = max((i + 1 for i, v in enumerate(cab) if v not in (None, "")), default=0)
    chaves = _chaves_cabecalho(cab[:ncol])
    estilos = [copy(ws.cell(2, c + 1)._style) for c in range(ncol)]
    if ws.max_row >= 2:
        ws.delete_rows(2, ws.max_row)
    if coluna_motivo:
        for titulo, off in (("MOTIVO DA SEGREGAÇÃO", 1), ("STATUS", 2), ("ALERTAS", 3)):
            c = ws.cell(1, ncol + off, titulo)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="C00000")
    for r, ln in enumerate(linhas, start=2):
        for c, chave in enumerate(chaves, start=1):
            cel = ws.cell(r, c)
            cel._style = copy(estilos[c - 1])
            v = _valor_saida(ln, chave)
            cel.value = v
            if chave in ("DEBITO", "CREDITO"):
                cel.number_format = "0"
                revisar = ln.revisar_debito if chave == "DEBITO" else ln.revisar_credito
                if marcar_revisao and revisar and v is not None:
                    cel.fill = LARANJA
                    origem = ln.origem_debito if chave == "DEBITO" else ln.origem_credito
                    cel.comment = Comment(f"REVISAR: {origem}", "Automação Despesas")
            elif chave in COLUNAS_TEXTO and v is not None:
                cel.number_format = "@"
            elif chave in COLUNAS_DATA and isinstance(v, (dt.date, dt.datetime)):
                cel.number_format = "dd/mm/yyyy" if not isinstance(v, dt.datetime) or not (v.hour or v.minute) \
                    else "dd/mm/yyyy hh:mm:ss"
        if coluna_motivo:
            ws.cell(r, ncol + 1, " | ".join(ln.motivos))
            ws.cell(r, ncol + 2, ln.status)
            ws.cell(r, ncol + 3, " | ".join(ln.alertas))
    ultima_col = get_column_letter(ncol + (3 if coluna_motivo else 0))
    ws.auto_filter.ref = f"A1:{ultima_col}{max(1, len(linhas) + 1)}"
    _salvar(wb, destino)
    return len(linhas)


# ============================================================================================
# 2) Relatório de conferência
# ============================================================================================
def _tabela(ws, cab: Sequence[str], linhas: Sequence[Sequence], larguras: Optional[Dict[int, int]] = None,
            moeda: Sequence[int] = (), datas: Sequence[int] = (), texto: Sequence[int] = (), linha_ini: int = 1):
    for c, t in enumerate(cab, start=1):
        cel = ws.cell(linha_ini, c, t)
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = AZUL_CAB
        cel.alignment = Alignment(wrap_text=True, vertical="center")
        cel.border = BORDA
    for r, ln in enumerate(linhas, start=linha_ini + 1):
        for c, v in enumerate(ln, start=1):
            cel = ws.cell(r, c, v)
            cel.border = BORDA
            if c in moeda:
                cel.number_format = FMT_MOEDA
            elif c in datas:
                cel.number_format = "dd/mm/yyyy"
            elif c in texto:
                cel.number_format = "@"
    ws.freeze_panes = ws.cell(linha_ini + 1, 1)
    ws.auto_filter.ref = f"A{linha_ini}:{get_column_letter(len(cab))}{max(linha_ini, linha_ini + len(linhas))}"
    for c in range(1, len(cab) + 1):
        ws.column_dimensions[get_column_letter(c)].width = (larguras or {}).get(c, 16)
    ws.row_dimensions[linha_ini].height = 32


def gravar_conferencia(destino: Path, resumo: List[tuple], arquivos: List[list], linhas: List[LinhaDespesa],
                       inconsist: List[Inconsistencia], comparativos: List[ComparativoFiscal],
                       base: BaseConhecimento) -> None:
    wb = Workbook()
    # ---------------- Resumo
    ws = wb.active
    ws.title = "Resumo"
    ws.column_dimensions["A"].width = 58
    ws.column_dimensions["B"].width = 70
    for r, (k, v) in enumerate(resumo, start=1):
        a = ws.cell(r, 1, k)
        b = ws.cell(r, 2, v)
        if v is None and k:
            a.font = Font(bold=True, color="FFFFFF", size=12)
            a.fill = AZUL_CAB
            ws.cell(r, 2).fill = AZUL_CAB
        else:
            a.font = Font(bold=True)
            if isinstance(v, float):
                b.number_format = FMT_MOEDA
            b.alignment = Alignment(horizontal="left", wrap_text=True)
            if isinstance(v, str) and (v.startswith("DIVERGENTE") or v.startswith("ATENÇÃO")):
                b.fill = VERMELHO
            elif isinstance(v, str) and v.startswith("OK"):
                b.fill = VERDE

    # ---------------- Linhas (todas, com a decisão do motor)
    ws = wb.create_sheet("Linhas")
    cab = ["Arquivo", "Linha", "Id", "Número", "Fornecedor", "CNPJ/CPF", "Emissão", "Competência ERP", "Natureza",
           "Banco", "Valor parcela", "DÉBITO", "Descrição débito", "Classif. débito", "Origem do débito",
           "CRÉDITO", "Descrição crédito", "Classif. crédito", "Origem do crédito", "STATUS", "DESTINO", "Motivo",
           "Alertas", "NF no Fiscal", "Lançamento existente"]
    dados = [[ln.arquivo, ln.linha_arquivo, ln.id, ln.numero, ln.razao, ln.cnpj, ln.emissao, ln.competencia_erp,
              ln.natureza, ln.banco, ln.valor, ln.debito, base.descricao(ln.debito), base.classificacao(ln.debito),
              ln.origem_debito, ln.credito, base.descricao(ln.credito), base.classificacao(ln.credito),
              ln.origem_credito, ln.status, ln.destino, " | ".join(ln.motivos), " | ".join(ln.alertas), ln.fiscal,
              ln.lancamento] for ln in linhas]
    _tabela(ws, cab, dados, {1: 22, 4: 16, 5: 38, 6: 16, 9: 40, 13: 34, 15: 40, 17: 38, 19: 46, 22: 34, 23: 70,
                             24: 50, 25: 52}, moeda=[11], datas=[7], texto=[4, 6])
    for r, ln in enumerate(linhas, start=2):
        cor = {"OK": VERDE, "REVISAR": AMARELO, "PENDENTE": VERMELHO}.get(ln.status)
        if cor:
            ws.cell(r, 20).fill = cor
        ws.cell(r, 21).fill = VERDE if ln.destino == "IMPORTAR" else CINZA

    # ---------------- Inconsistências (uma linha por ocorrência)
    ws = wb.create_sheet("Inconsistencias")
    cab = ["Id", "Número/NF", "Fornecedor", "CNPJ/CPF", "Tipo", "Detalhe", "Valor Despesas (R$)",
           "Valor referência (R$)", "Diferença (R$)", "Causa provável"]
    _tabela(ws, cab, [[i.id, i.numero, i.fornecedor, i.cnpj, i.tipo, i.detalhe, i.valor_despesas, i.valor_referencia,
                       i.diferenca, i.causa] for i in inconsist],
            {3: 38, 4: 20, 5: 30, 6: 70, 10: 60}, moeda=[7, 8, 9], texto=[2, 4])

    # ---------------- Fiscal x Despesas
    ws = wb.create_sheet("Fiscal_x_Despesas")
    cab = ["CNPJ/CPF", "NF", "Fornecedor", "Data entrada", "CFOP", "Acumulador", "Valor contábil Entradas (R$)",
           "Retenções (R$)", "Soma parcelas Despesas (R$)", "Diferença (R$)", "Ids Despesas", "DÉBITO Despesas",
           "DÉBITO usado pelo Fiscal", "Classificação da diferença"]
    _tabela(ws, cab, [[util.formata_cnpj(c.cnpj), c.nota, c.fornecedor, c.data_entrada, c.cfops, c.acumuladores,
                       c.valor_entradas, c.retencoes, c.valor_despesas, c.diferenca, c.ids, c.debitos_despesas,
                       c.debitos_fiscal, c.classificacao] for c in comparativos],
            {1: 20, 3: 38, 11: 30, 14: 60}, moeda=[7, 8, 9, 10], datas=[4], texto=[1, 2])

    # ---------------- De-Para utilizados
    ws = wb.create_sheet("DePara_Fornecedores")
    _tabela(ws, ["CNPJ/CPF", "Nome", "Conta CRÉDITO", "Descrição da conta", "Ocorrências", "Fontes", "Última evidência",
                 "Outras contas já usadas"], base.visao_fornecedores(), {1: 18, 2: 40, 4: 40, 6: 44, 8: 30}, texto=[1])
    ws = wb.create_sheet("DePara_Naturezas")
    _tabela(ws, ["Chave natureza", "Natureza", "CNPJ fornecedor (vazio = qualquer)", "Conta DÉBITO", "Descrição da conta",
                 "Ocorrências", "Fontes", "Outras contas já usadas"], base.visao_naturezas(),
            {2: 44, 3: 20, 5: 40, 7: 44, 8: 30}, texto=[1, 3])
    ws = wb.create_sheet("Bancos")
    _tabela(ws, ["Banco no ERP", "Conta contábil", "Descrição", "Crédito direto no banco", "Origem", "Observação"],
            [[b["nome"], b["conta"], base.descricao(b["conta"]), "SIM" if b["direto"] else "NÃO", b["origem"], b["obs"]]
             for b in sorted(base.bancos.values(), key=lambda x: x["nome"])], {1: 24, 3: 30, 6: 60})

    # ---------------- Arquivos analisados
    ws = wb.create_sheet("Arquivos")
    _tabela(ws, ["Arquivo", "Aba", "Tipo identificado", "Empresa", "CNPJ", "Período", "Registros", "Totais/controle",
                 "Situação", "Motivo"], arquivos, {1: 40, 2: 18, 3: 18, 4: 34, 5: 20, 6: 24, 8: 60, 9: 14, 10: 60},
            texto=[5])
    _salvar(wb, destino)


# ============================================================================================
# 3) Log de conferência em texto
# ============================================================================================
def gravar_log(destino: Path, linhas_txt: List[str]) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("\n".join(linhas_txt) + "\n", encoding="utf-8-sig")
