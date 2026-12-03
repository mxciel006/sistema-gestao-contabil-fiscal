"""Conferência em tela e em PDF.

Fonte única: a planilha Conferencia_<CNPJ>_<AAAA-MM>.xlsx gravada pelo motor (despesas_auto.exportador).
Ler o arquivo gerado, em vez de recalcular, garante que tela, PDF e Excel mostram exatamente a mesma coisa.
"""
from __future__ import annotations

import datetime as dt
import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional, Tuple

from openpyxl import load_workbook

ABAS = {  # nome da aba no Excel -> título na tela
    "Resumo": "Resumo",
    "Linhas": "Linhas e decisões",
    "Inconsistencias": "Inconsistências",
    "Fiscal_x_Despesas": "Fiscal x Despesas",
    "Arquivos": "Arquivos analisados",
    "DePara_Fornecedores": "De-Para fornecedores",
    "DePara_Naturezas": "De-Para naturezas",
    "Bancos": "Bancos",
}
# colunas da aba Linhas que vão para o PDF (as 25 não cabem numa página)
COLUNAS_PDF_LINHAS = ["Id", "Número", "Fornecedor", "CNPJ/CPF", "Emissão", "Valor parcela", "DÉBITO", "CRÉDITO",
                      "STATUS", "DESTINO", "Motivo", "Alertas"]
COLUNAS_PDF_FISCAL = ["CNPJ/CPF", "NF", "Fornecedor", "Valor contábil Entradas (R$)", "Soma parcelas Despesas (R$)",
                      "Diferença (R$)", "Ids Despesas", "Classificação da diferença"]
ABAS_PDF = ["Inconsistencias", "Arquivos"]  # completas; De-Para e Bancos ficam na tela e no Excel


def numero_br(v: float) -> str:
    txt = f"{v:,.2f}"
    return txt.replace(",", "X").replace(".", ",").replace("X", ".")


def _eh_moeda(titulo: str) -> bool:
    t = (titulo or "").lower()
    return "(r$)" in t or t.startswith("valor") or t.endswith(" r$")


def formatar(v, moeda: bool = False) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.strftime("%d/%m/%Y") if not (v.hour or v.minute or v.second) else v.strftime("%d/%m/%Y %H:%M")
    if isinstance(v, dt.date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, bool):
        return "Sim" if v else "Não"
    if isinstance(v, int) and moeda:
        return numero_br(float(v))
    if isinstance(v, float):
        if moeda or not v.is_integer():
            return numero_br(v)
        return str(int(v))
    return str(v)


@dataclass
class SecaoResumo:
    titulo: str
    itens: List[Tuple[str, str, str]] = field(default_factory=list)  # (rótulo, valor, classe: ok/divergente/"")


@dataclass
class Tabela:
    aba: str
    titulo: str
    cabecalho: List[str]
    linhas: List[List[str]]
    moeda: List[bool]

    def coluna(self, nome: str) -> Optional[int]:
        return self.cabecalho.index(nome) if nome in self.cabecalho else None


@dataclass
class Conferencia:
    arquivo: Path
    resumo: List[SecaoResumo]
    tabelas: List[Tabela]

    def tabela(self, aba: str) -> Optional[Tabela]:
        return next((t for t in self.tabelas if t.aba == aba), None)

    def valor_resumo(self, rotulo: str) -> Optional[str]:
        for s in self.resumo:
            for k, v, _ in s.itens:
                if k == rotulo:
                    return v
        return None


def ler(arquivo: Path) -> Conferencia:
    wb = load_workbook(arquivo, read_only=True, data_only=True)
    try:
        resumo: List[SecaoResumo] = []
        if "Resumo" in wb.sheetnames:
            for rot, val in wb["Resumo"].iter_rows(min_col=1, max_col=2, values_only=True):
                if rot in (None, "") and val in (None, ""):
                    continue
                if val is None:  # título de seção
                    resumo.append(SecaoResumo(str(rot)))
                    continue
                if not resumo:
                    resumo.append(SecaoResumo(""))
                texto = formatar(val, moeda="R$" in str(rot))
                classe = "divergente" if texto.startswith(("DIVERGENTE", "ATENÇÃO")) else \
                    "ok" if texto.startswith("OK") else ""
                resumo[-1].itens.append((str(rot or ""), texto, classe))
        tabelas = []
        for aba, titulo in ABAS.items():
            if aba == "Resumo" or aba not in wb.sheetnames:
                continue
            linhas = list(wb[aba].iter_rows(values_only=True))
            if not linhas:
                continue
            cab = [str(c) if c is not None else "" for c in linhas[0]]
            while cab and cab[-1] == "":
                cab.pop()
            moeda = [_eh_moeda(c) for c in cab]
            corpo = []
            for ln in linhas[1:]:
                vals = list(ln[:len(cab)]) + [None] * (len(cab) - len(ln))
                if all(v in (None, "") for v in vals):
                    continue
                corpo.append([formatar(v, moeda[i]) for i, v in enumerate(vals)])
            tabelas.append(Tabela(aba, titulo, cab, corpo, moeda))
        return Conferencia(Path(arquivo), resumo, tabelas)
    finally:
        wb.close()


def filtrar_linhas(t: Tabela, destino: str = "", status: str = "", busca: str = "") -> List[List[str]]:
    i_dest, i_stat = t.coluna("DESTINO"), t.coluna("STATUS")
    busca = (busca or "").strip().lower()
    out = []
    for ln in t.linhas:
        if destino and i_dest is not None and ln[i_dest] != destino:
            continue
        if status and i_stat is not None and ln[i_stat] != status:
            continue
        if busca and not any(busca in c.lower() for c in ln):
            continue
        out.append(ln)
    return out


# ---------------------------------------------------------------------------- PDF
def gerar_pdf(conf: Conferencia, titulo: str, subtitulo: str, rodape: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_RIGHT
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import (LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle)
    from xml.sax.saxutils import escape

    marinho = colors.HexColor("#0B2545")
    claro = colors.HexColor("#EEF2F8")
    borda = colors.HexColor("#C9D2E0")
    verde, vermelho = colors.HexColor("#E5F4EC"), colors.HexColor("#FBE6E6")
    amarelo, cinza = colors.HexColor("#FFF4D9"), colors.HexColor("#F2F2F2")

    est = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=est["Heading1"], textColor=marinho, fontSize=16, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=est["Heading2"], textColor=marinho, fontSize=12, spaceBefore=8, spaceAfter=4)
    sub = ParagraphStyle("sub", parent=est["Normal"], fontSize=9, textColor=colors.HexColor("#5B6578"))
    cel = ParagraphStyle("cel", parent=est["Normal"], fontSize=6.6, leading=8)
    cel_dir = ParagraphStyle("celd", parent=cel, alignment=TA_RIGHT)
    cab = ParagraphStyle("cab", parent=cel, textColor=colors.white, fontName="Helvetica-Bold")
    res_k = ParagraphStyle("rk", parent=est["Normal"], fontSize=8.5, leading=10.5, fontName="Helvetica-Bold")
    res_v = ParagraphStyle("rv", parent=est["Normal"], fontSize=8.5, leading=10.5)

    pagina = landscape(A4)
    largura_util = pagina[0] - 24 * mm

    def p(txt, estilo):
        return Paragraph(escape(txt or "").replace("\n", "<br/>"), estilo)

    def tabela(cabecalho, linhas, moeda, pesos, cores=None):
        total = sum(pesos)
        larg = [largura_util * w / total for w in pesos]
        dados = [[p(c, cab) for c in cabecalho]]
        for ln in linhas:
            dados.append([p(v, cel_dir if moeda[i] else cel) for i, v in enumerate(ln)])
        t = LongTable(dados, colWidths=larg, repeatRows=1)
        estilo = [("BACKGROUND", (0, 0), (-1, 0), marinho), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                  ("GRID", (0, 0), (-1, -1), 0.3, borda), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, claro]),
                  ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
                  ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]
        estilo += cores or []
        t.setStyle(TableStyle(estilo))
        return t

    def recorte(t: Tabela, colunas: List[str]):
        idx = [t.coluna(c) for c in colunas if t.coluna(c) is not None]
        return ([t.cabecalho[i] for i in idx], [[ln[i] for i in idx] for ln in t.linhas], [t.moeda[i] for i in idx])

    def pesos_auto(cabecalho, linhas):
        out = []
        for i, c in enumerate(cabecalho):
            maior = max([len(c)] + [len(ln[i]) for ln in linhas[:300]])
            out.append(min(max(maior, 6), 60))
        return out

    hist = []
    hist.append(p(titulo, h1))
    hist.append(p(subtitulo, sub))
    hist.append(Spacer(1, 4 * mm))

    # Resumo
    dados, cores = [], []
    for s in conf.resumo:
        if s.titulo:
            dados.append([p(s.titulo, ParagraphStyle("sec", parent=res_k, textColor=colors.white)), ""])
            cores += [("BACKGROUND", (0, len(dados) - 1), (-1, len(dados) - 1), marinho),
                      ("SPAN", (0, len(dados) - 1), (-1, len(dados) - 1))]
        for k, v, classe in s.itens:
            dados.append([p(k, res_k), p(v, res_v)])
            if classe:
                cores.append(("BACKGROUND", (1, len(dados) - 1), (1, len(dados) - 1),
                              verde if classe == "ok" else vermelho))
    if dados:
        t = LongTable(dados, colWidths=[largura_util * .42, largura_util * .58], repeatRows=0)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, borda), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)] + cores))
        hist.append(t)

    # Linhas e decisões
    lin = conf.tabela("Linhas")
    if lin:
        hist += [PageBreak(), p(f"Linhas e decisões ({len(lin.linhas)})", h2)]
        c, ls, m = recorte(lin, COLUNAS_PDF_LINHAS)
        cores = []
        i_st, i_de = (c.index("STATUS") if "STATUS" in c else None), (c.index("DESTINO") if "DESTINO" in c else None)
        for r, ln in enumerate(ls, start=1):
            if i_st is not None:
                cor = {"OK": verde, "REVISAR": amarelo, "PENDENTE": vermelho}.get(ln[i_st])
                if cor:
                    cores.append(("BACKGROUND", (i_st, r), (i_st, r), cor))
            if i_de is not None:
                cores.append(("BACKGROUND", (i_de, r), (i_de, r), verde if ln[i_de] == "IMPORTAR" else cinza))
        hist.append(tabela(c, ls, m, [5, 9, 20, 11, 7, 9, 6, 6, 7, 8, 22, 30][:len(c)], cores))
        hist.append(p("Colunas completas (descrições e origens das contas, natureza, banco, NF no Fiscal, lançamento "
                      "existente) na tela do sistema e na planilha de Conferência.", sub))

    for aba in ABAS_PDF:
        t = conf.tabela(aba)
        if t:
            hist += [PageBreak(), p(f"{t.titulo} ({len(t.linhas)})", h2)]
            hist.append(tabela(t.cabecalho, t.linhas, t.moeda, pesos_auto(t.cabecalho, t.linhas)) if t.linhas
                        else p("Nenhum registro.", sub))
        if aba == "Inconsistencias":
            fx = conf.tabela("Fiscal_x_Despesas")
            if fx:
                hist += [PageBreak(), p(f"{fx.titulo} ({len(fx.linhas)})", h2)]
                c, ls, m = recorte(fx, COLUNAS_PDF_FISCAL)
                hist.append(tabela(c, ls, m, pesos_auto(c, ls)) if ls else p("Nenhum registro.", sub))

    def decorar(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(marinho)
        canvas.rect(0, pagina[1] - 7 * mm, pagina[0], 7 * mm, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 8)
        canvas.drawString(12 * mm, pagina[1] - 4.7 * mm, "SISTEMA DESPESAS9 · SISTEMA")
        canvas.drawRightString(pagina[0] - 12 * mm, pagina[1] - 4.7 * mm, titulo)
        canvas.setFillColor(colors.HexColor("#5B6578"))
        canvas.setFont("Helvetica", 7)
        canvas.drawString(12 * mm, 6 * mm, rodape)
        canvas.drawRightString(pagina[0] - 12 * mm, 6 * mm, f"Página {doc.page}")
        canvas.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=pagina, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=12 * mm,
                            bottomMargin=12 * mm, title=titulo, author="Sistema Despesas - Sistema")
    doc.build(hist, onFirstPage=decorar, onLaterPages=decorar)
    return buffer.getvalue()
