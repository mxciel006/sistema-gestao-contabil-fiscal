"""Exportação para Excel das calculadoras "de planilha" da tela Cálculos (padrão multi-setor, 01/12/2026).

O cálculo acontece no navegador (como nas demais calculadoras); o navegador manda as tabelas JÁ CALCULADAS e este módulo
só monta o .xlsx (sem fórmula, sem regra de negócio). Assim a mesma rota serve para qualquer calculadora futura.

Formato aceito (JSON):
  {"titulo": "Escala 5x2", "arquivo": "Escala_5x2_2026-11",
   "abas": [{"nome": "Cobertura", "titulo": "Cobertura por cargo", "info": ["Jornada: 44h", ...],
             "colunas": ["Cargo", "Seg", ...], "linhas": [["Caixa", "2/2", ...], ...],
             "destaques": {"FALTA": "erro", "OK": "ok", ...}}]}
Nada é gravado no servidor.
"""
from __future__ import annotations

import io
import re
from typing import Dict

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

MAX_ABAS = 12
MAX_LINHAS = 5000
MAX_COLUNAS = 60
MAX_TEXTO = 200
CORES = {"ok": ("E6F4EA", "137333"), "erro": ("FCE8E6", "C5221F"), "aviso": ("FEF7E0", "B06000"),
         "info": ("E8F0FE", "1A56DB"), "neutro": ("F1F3F4", "5F6368")}


class ErroExportacao(ValueError):
    pass


def _texto(v) -> str:
    s = "" if v is None else str(v)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)[:MAX_TEXTO]


def _celula(ws, linha: int, coluna: int, valor):
    cel = ws.cell(linha, coluna, valor)
    if isinstance(valor, str) and valor.startswith("="):
        cel.data_type = "s"  # texto vindo do navegador nunca vira fórmula
    return cel


def _numero(s: str):
    if re.fullmatch(r"-?\d+", s or ""):
        return int(s)
    return None


def _nome_aba(nome: str, usados: set) -> str:
    base = re.sub(r"[\[\]:*?/\\]", " ", str(nome or "Planilha")).strip()[:28] or "Planilha"
    final, n = base, 2
    while final.lower() in usados:
        final, n = f"{base[:25]} {n}", n + 1
    usados.add(final.lower())
    return final


def validar(dados: Dict) -> Dict:
    if not isinstance(dados, dict) or not isinstance(dados.get("abas"), list) or not dados["abas"]:
        raise ErroExportacao("Nada para exportar.")
    if len(dados["abas"]) > MAX_ABAS:
        raise ErroExportacao("Abas demais para exportar.")
    for aba in dados["abas"]:
        if not isinstance(aba, dict) or not isinstance(aba.get("colunas"), list) or not isinstance(aba.get("linhas"), list):
            raise ErroExportacao("Formato inválido.")
        if len(aba["colunas"]) > MAX_COLUNAS or len(aba["linhas"]) > MAX_LINHAS:
            raise ErroExportacao("Tabela grande demais para exportar.")
        if any(not isinstance(l, list) or len(l) > MAX_COLUNAS for l in aba["linhas"]):
            raise ErroExportacao("Formato inválido.")
    return dados


def nome_arquivo(dados: Dict) -> str:
    base = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(dados.get("arquivo") or dados.get("titulo") or "Calculo")).strip("_")
    return (base[:80] or "Calculo") + ".xlsx"


def gerar(dados: Dict) -> bytes:
    dados = validar(dados)
    wb = Workbook()
    wb.remove(wb.active)
    usados: set = set()
    negrito = Font(bold=True)
    cab_fundo = PatternFill("solid", fgColor="E8EAED")
    for aba in dados["abas"]:
        ws = wb.create_sheet(_nome_aba(aba.get("nome"), usados))
        linha = 1
        titulo = _texto(aba.get("titulo") or dados.get("titulo") or "")
        if titulo:
            _celula(ws, linha, 1, titulo).font = Font(bold=True, size=13)
            linha += 1
        for info in (aba.get("info") or [])[:20]:
            _celula(ws, linha, 1, _texto(info)).font = Font(italic=True, color="5F6368")
            linha += 1
        if linha > 1:
            linha += 1
        cab = linha
        for j, c in enumerate(aba["colunas"], 1):
            cel = _celula(ws, cab, j, _texto(c))
            cel.font, cel.fill = negrito, cab_fundo
            cel.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        destaques = {str(k): str(v) for k, v in (aba.get("destaques") or {}).items() if v in CORES}
        larguras = [len(_texto(c)) for c in aba["colunas"]]
        for i, l in enumerate(aba["linhas"], 1):
            for j, v in enumerate(l, 1):
                s = _texto(v)
                n = _numero(s)
                cel = _celula(ws, cab + i, j, n if n is not None else s)
                if s in destaques:
                    fundo, cor = CORES[destaques[s]]
                    cel.fill, cel.font = PatternFill("solid", fgColor=fundo), Font(bold=True, color=cor)
                if j > 1:
                    cel.alignment = Alignment(horizontal="center")
                if j <= len(larguras):
                    larguras[j - 1] = max(larguras[j - 1], len(s))
                else:
                    larguras.append(len(s))
        for j, w in enumerate(larguras, 1):
            ws.column_dimensions[get_column_letter(j)].width = min(max(w + 2, 5), 45)
        ws.freeze_panes = ws.cell(cab + 1, 2)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()

