"""Agenda de vencimentos (30/11/2026, pedido do usuário: visão geral e prazos; conclusão em lote).

- Lista, por dia de prazo interno, as etapas pendentes (fechamentos) e as tarefas sem etapas ainda abertas do setor.
  Atrasadas sempre no topo. Período: 7, 14 ou 31 dias a partir de hoje.
- Colaborador vê só o que está com ele na carteira; Admin e coordenador do setor veem o setor inteiro (mesma regra
  das telas de tarefas) e um resumo por responsável.
- Conclusão em lote: qualquer responsável conclui as etapas que ele pode marcar (as dele; Admin todas), sem passo
  extra de confirmação (decisão do usuário). Cada etapa segue a mesma regra e histórico da tela da tarefa.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Dict, List, Optional

PERIODOS = {"7": "Próximos 7 dias", "14": "Próximos 14 dias", "31": "Próximos 31 dias"}
DIAS_SEMANA = ["segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo"]
_ABERTAS = ("PENDENTE", "ANDAMENTO", "DEVOLVIDA", "REVISAO")


def itens(con: sqlite3.Connection, departamento: str, hoje: dt.date, dias: int,
          responsavel_id: Optional[int] = None) -> List[Dict]:
    ate = (hoje + dt.timedelta(days=dias - 1)).isoformat()
    filtro, args = "", []
    if responsavel_id is not None:
        filtro, args = " AND t.responsavel_id = ?", [responsavel_id]
    marc = ",".join("?" * len(_ABERTAS))
    base = ("FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id JOIN empresas e ON e.cnpj = t.empresa "
            "LEFT JOIN usuarios u ON u.id = t.responsavel_id WHERE t.arquivada_em IS NULL AND e.ativa = 1 AND t.departamento = ? "
            f"AND t.status IN ({marc})")
    etapas_ = con.execute(
        "SELECT te.id etapa_id, te.nome item, te.prazo, te.vencimento, te.modelo_id, t.id tarefa_id, t.status, "
        "t.responsavel_id, t.competencia, m.nome obrigacao, e.apelido, e.nome empresa_nome, e.codigo, u.nome resp_nome, "
        "(SELECT COUNT(*) FROM comprovantes c WHERE c.etapa_id = te.id AND c.removido_em IS NULL AND c.expirado_em IS NULL) "
        "comprov FROM tarefa_etapas te JOIN tarefas t ON t.id = te.tarefa_id JOIN modelos_obrigacao m ON m.id = t.modelo_id "
        "JOIN empresas e ON e.cnpj = t.empresa LEFT JOIN usuarios u ON u.id = t.responsavel_id "
        f"WHERE t.arquivada_em IS NULL AND e.ativa = 1 AND t.departamento = ? AND t.status IN ({marc}) AND te.situacao = 'PENDENTE' "
        f"AND te.prazo IS NOT NULL AND te.prazo <= ?{filtro}", [departamento, *_ABERTAS, ate, *args]).fetchall()
    sem_etapas = con.execute(
        "SELECT NULL etapa_id, m.nome item, t.prazo, t.vencimento, t.modelo_id, t.id tarefa_id, t.status, t.responsavel_id, "
        "t.competencia, m.nome obrigacao, e.apelido, e.nome empresa_nome, e.codigo, u.nome resp_nome, 0 comprov "
        f"{base} AND t.prazo IS NOT NULL AND t.prazo <= ? AND NOT EXISTS (SELECT 1 FROM tarefa_etapas te WHERE "
        f"te.tarefa_id = t.id){filtro}", [departamento, *_ABERTAS, ate, *args]).fetchall()
    saida = []
    for r in list(etapas_) + list(sem_etapas):
        d = dict(r)
        d["dias"] = (dt.date.fromisoformat(d["prazo"]) - hoje).days
        d["atrasada"] = d["dias"] < 0
        d["empresa"] = d["apelido"] or d["empresa_nome"]
        saida.append(d)
    saida.sort(key=lambda x: (x["prazo"], x["item"].lower(), (x["empresa"] or "").lower()))
    return saida


def agrupar(lista: List[Dict], hoje: dt.date) -> List[Dict]:
    """[{rotulo, data, atrasadas?, itens: [...], por_item: [(nome, n)]}] — atrasadas juntas no topo."""
    grupos: List[Dict] = []
    atrasadas = [x for x in lista if x["atrasada"]]
    if atrasadas:
        grupos.append({"chave": "atrasadas", "rotulo": "Atrasadas", "atrasadas": True, "itens": atrasadas})
    dias: Dict[str, List[Dict]] = {}
    for x in lista:
        if not x["atrasada"]:
            dias.setdefault(x["prazo"], []).append(x)
    for data in sorted(dias):
        d = dt.date.fromisoformat(data)
        quando = "Hoje" if d == hoje else ("Amanhã" if d == hoje + dt.timedelta(days=1) else DIAS_SEMANA[d.weekday()].capitalize())
        grupos.append({"chave": data, "rotulo": f"{quando}, {d:%d/%m}", "atrasadas": False, "itens": dias[data]})
    for gr in grupos:
        cont: Dict[str, int] = {}
        for x in gr["itens"]:
            cont[x["item"]] = cont.get(x["item"], 0) + 1
        gr["por_item"] = sorted(cont.items(), key=lambda c: (-c[1], c[0].lower()))
    return grupos


def resumo(lista: List[Dict], hoje: dt.date) -> Dict:
    fim_semana = hoje + dt.timedelta(days=6 - hoje.weekday())
    pessoas: Dict[str, Dict] = {}
    for x in lista:
        p = pessoas.setdefault(x["resp_nome"] or "sem responsável", {"total": 0, "atrasadas": 0})
        p["total"] += 1
        p["atrasadas"] += x["atrasada"]
    return {"atrasadas": sum(x["atrasada"] for x in lista), "hoje": sum(x["dias"] == 0 for x in lista),
            "semana": sum(0 <= x["dias"] and dt.date.fromisoformat(x["prazo"]) <= fim_semana for x in lista),
            "total": len(lista),
            "por_pessoa": sorted(pessoas.items(), key=lambda p: (-p[1]["atrasadas"], -p[1]["total"], p[0].lower()))}
