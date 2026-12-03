"""Histórico de MVA ajustado (calculadora ICMS-ST por NF do Fiscal, 01/12/2026; antiga aba _Historico_MVA).

Compartilhado pela equipe do Fiscal. O servidor RECALCULA a MVA ajustada e recusa o que a planilha recusava:
percentual negativo, alíquota >= 100% e MVA ajustada menor que a MVA original.
Fórmula: MVA ajustada = ((1 + MVA ST) × (1 − alíq. interestadual) ÷ (1 − alíq. interna) − 1) × 100.
"""
from __future__ import annotations

import sqlite3
from decimal import Decimal, InvalidOperation
from typing import Dict, List

from . import db

LIMITE_LISTA = 200


class ErroMVA(ValueError):
    pass


def _pct(v, nome: str) -> Decimal:
    try:
        d = Decimal(str(v).strip().replace(",", "."))
    except (InvalidOperation, AttributeError):
        raise ErroMVA(f"Informe {nome}.")
    if not d.is_finite():
        raise ErroMVA(f"Informe {nome}.")
    return d


def calcular(mva_st, aliq_inter, aliq_interna) -> Decimal:
    m, i, n = _pct(mva_st, "a MVA ST"), _pct(aliq_inter, "a alíquota interestadual"), _pct(aliq_interna, "a alíquota interna")
    if m < 0 or i < 0 or i >= 100 or n < 0 or n >= 100:
        raise ErroMVA("Verificar alíquotas.")
    aj = ((1 + m / 100) * (1 - i / 100) / (1 - n / 100) - 1) * 100
    if aj < m:
        raise ErroMVA("MVA ajustada menor que a MVA original: cálculo recusado (como na planilha).")
    return aj


def salvar(con: sqlite3.Connection, dados: Dict, usuario, agora=None) -> int:
    descricao = str(dados.get("descricao") or "").strip()[:120]
    if not descricao:
        raise ErroMVA("Informe a descrição do item.")
    aj = calcular(dados.get("mva_st"), dados.get("aliq_inter"), dados.get("aliq_interna"))
    q = lambda v: str(_pct(v, "").quantize(Decimal("0.0001")))  # noqa: E731
    cur = con.execute(
        "INSERT INTO historico_mva (descricao, item, mva_st, aliq_inter, aliq_interna, mva_ajustada, criado_em, "
        "criado_por, usuario_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (descricao, str(dados.get("item") or "").strip()[:40], q(dados.get("mva_st")), q(dados.get("aliq_inter")),
         q(dados.get("aliq_interna")), str(aj.quantize(Decimal("0.0001"))), db.agora_txt(agora),
         usuario["nome"], usuario["id"]))
    return cur.lastrowid


def listar(con: sqlite3.Connection, busca: str = "") -> List[Dict]:
    termo = f"%{(busca or '').strip()}%"
    linhas = con.execute(
        "SELECT id, descricao, item, mva_st, aliq_inter, aliq_interna, mva_ajustada, criado_em, criado_por "
        "FROM historico_mva WHERE descricao LIKE ? OR item LIKE ? ORDER BY id DESC LIMIT ?",
        (termo, termo, LIMITE_LISTA)).fetchall()
    return [dict(r) for r in linhas]
