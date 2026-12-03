"""Fechamento por empresa (27/11/2026, pedido do usuário para o Fiscal).

- 1 tarefa por empresa e competência (modelo com papel FECHAMENTO, ex.: "Fechamento Fiscal").
- As etapas são as obrigações do setor (modelos com papel ETAPA) que valem para a empresa na competência: perfil
  (regime, UF/município, característica), vigência, periodicidade e ajuste manual da empresa (sempre/nunca gerar).
- Cada etapa guarda o prazo interno e o vencimento legal; ficam em ordem de vencimento ("próxima" = a que vence
  primeiro). O prazo do card da tarefa = o menor prazo entre as etapas pendentes.
- "Não se aplica" na etapa passa para a competência seguinte da mesma empresa (pode desfazer).
- Tarefa aberta é sincronizada a cada geração: entra a obrigação que passou a valer (característica marcada depois)
  e sai a etapa ainda pendente que deixou de valer. Etapas concluídas/"não se aplica" nunca são apagadas.
- Liberação dos outros setores: pela ETAPA marcada "libera os outros setores" (ex.: PGDAS-D e DAS, PIS e Cofins).
"""
from __future__ import annotations

import sqlite3
from typing import Dict, List

from . import perfil_fiscal


def modelos_etapa(con: sqlite3.Connection, departamento: str) -> list:
    return con.execute("SELECT * FROM modelos_obrigacao WHERE departamento = ? AND papel = 'ETAPA' AND ativo = 1 "
                       "ORDER BY nome COLLATE NOCASE", (departamento,)).fetchall()


def itens_da_empresa(e, comp: str, mods: list, cal: "perfil_fiscal.Calendario", ajs: Dict) -> List[Dict]:
    """Obrigações (modelos ETAPA) que valem para a empresa na competência, com prazo e vencimento."""
    from . import tarefas
    saida = []
    for m in mods:
        if not (tarefas.aplica_na_competencia(m, comp) and perfil_fiscal.na_vigencia(m, comp)):
            continue
        aj = ajs.get((e["cnpj"], m["id"]))
        gera, _ = perfil_fiscal.decidir(m, e, comp, aj)
        if not gera:
            continue
        venc, prazo = perfil_fiscal.datas(m, comp, cal.para(m["esfera"], e["uf"], e["municipio"]),
                                          aj["dia_proprio"] if aj else None)
        saida.append({"m": m, "vencimento": venc, "prazo": prazo})
    saida.sort(key=lambda x: (x["vencimento"] or "9999", x["m"]["nome"].lower()))
    return saida


def _herdadas(con: sqlite3.Connection, tid: int, e, modelo_id: int, comp: str) -> set:
    """Obrigações marcadas 'não se aplica' no fechamento anterior da mesma empresa."""
    ant = con.execute("SELECT id FROM tarefas WHERE empresa = ? AND modelo_id = ? AND competencia < ? "
                      "AND arquivada_em IS NULL ORDER BY competencia DESC LIMIT 1", (e["cnpj"], modelo_id, comp)).fetchone()
    if not ant:
        return set()
    return {r["modelo_id"] for r in con.execute("SELECT modelo_id FROM tarefa_etapas WHERE tarefa_id = ? AND "
                                                "situacao = 'NAO_SE_APLICA' AND modelo_id IS NOT NULL", (ant["id"],))}


def sincronizar(con: sqlite3.Connection, tid: int, e, fech_modelo_id: int, comp: str, itens: List[Dict]) -> Dict:
    """Acerta as etapas da tarefa com as obrigações que valem agora; reordena por vencimento e recalcula o prazo."""
    atuais = {r["modelo_id"]: r for r in con.execute("SELECT * FROM tarefa_etapas WHERE tarefa_id = ? AND modelo_id IS "
                                                    "NOT NULL", (tid,))}
    validos = {x["m"]["id"] for x in itens}
    herda = _herdadas(con, tid, e, fech_modelo_id, comp) if not atuais else set()
    s = {"incluidas": 0, "retiradas": 0}
    for mid, r in atuais.items():
        if mid not in validos and r["situacao"] == "PENDENTE":
            con.execute("DELETE FROM tarefa_etapas WHERE id = ?", (r["id"],))
            s["retiradas"] += 1
    for x in itens:
        m = x["m"]
        if m["id"] in atuais:
            con.execute("UPDATE tarefa_etapas SET nome = ?, prazo = ?, vencimento = ? WHERE id = ? AND situacao = 'PENDENTE'",
                        (m["nome"], x["prazo"], x["vencimento"], atuais[m["id"]]["id"]))
            continue
        nsa = m["id"] in herda
        con.execute("INSERT INTO tarefa_etapas (tarefa_id, ordem, nome, situacao, por, obs, modelo_id, prazo, vencimento) "
                    "VALUES (?, (SELECT COALESCE(MAX(ordem), 0) + 1 FROM tarefa_etapas WHERE tarefa_id = ?), ?, ?, ?, ?, ?, ?, ?)",
                    (tid, tid, m["nome"], "NAO_SE_APLICA" if nsa else "PENDENTE", "sistema" if nsa else None,
                     "como na competência anterior" if nsa else None, m["id"], x["prazo"], x["vencimento"]))
        s["incluidas"] += 1
    reordenar(con, tid)
    recalcular_prazo(con, tid)
    return s


def reordenar(con: sqlite3.Connection, tid: int) -> None:
    linhas = con.execute("SELECT id FROM tarefa_etapas WHERE tarefa_id = ? ORDER BY COALESCE(vencimento, '9999'), "
                         "nome COLLATE NOCASE", (tid,)).fetchall()
    con.execute("UPDATE tarefa_etapas SET ordem = -id WHERE tarefa_id = ?", (tid,))   # ordem é única por tarefa
    for i, r in enumerate(linhas, start=1):
        con.execute("UPDATE tarefa_etapas SET ordem = ? WHERE id = ?", (i, r["id"]))


def recalcular_prazo(con: sqlite3.Connection, tid: int) -> None:
    """Card da tarefa: menor prazo/vencimento entre as etapas pendentes (sem pendentes: o último)."""
    r = con.execute("SELECT MIN(prazo) p, MIN(vencimento) v FROM tarefa_etapas WHERE tarefa_id = ? AND "
                    "situacao = 'PENDENTE' AND prazo IS NOT NULL", (tid,)).fetchone()
    if r["p"] is None:
        r = con.execute("SELECT MAX(prazo) p, MAX(vencimento) v FROM tarefa_etapas WHERE tarefa_id = ? AND prazo IS NOT NULL",
                        (tid,)).fetchone()
    if r["p"] is not None:
        con.execute("UPDATE tarefas SET prazo = ?, vencimento = ? WHERE id = ?", (r["p"], r["v"], tid))
