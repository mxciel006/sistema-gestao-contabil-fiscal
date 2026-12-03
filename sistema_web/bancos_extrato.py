"""Controle por banco na etapa "Importação de extrato" (03/12/2026, pedido do usuário).

Decisões do usuário (03/12/2026):
- Cadastro das contas bancárias na EMPRESA (empresa_bancos), editável na ficha e dentro da própria etapa. Nome
  obrigatório; banco, agência/conta e conta contábil opcionais (com plano carregado, a conta deve existir e ser
  analítica). Encerrar não apaga; histórico somente-inclusão.
- Primeira vez: com plano de contas carregado, sugere as contas analíticas dos grupos de bancos do Disponível
  (1.1.1.x com "BANCO" na descrição); sem plano, o colaborador cadastra. Depois vale o cadastro.
- A etapa marcada [Bancos] no modelo lista os bancos ATIVOS da empresa; cada um é marcado Importado ou Sem movimento
  (observação opcional; quem/quando automáticos). Marcar o último banco CONCLUI a etapa sozinha (↺ desfaz).
- Trava: com banco ativo sem marcação, a etapa não é concluída (nem pela Agenda em lote). Empresa sem banco
  cadastrado conclui normalmente, com aviso.
- Cadastram: responsável da carteira do Contábil, coordenador do Contábil e Admin. Marcam: quem marca as etapas.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Dict, List, Optional

from . import db

SITUACOES = {"IMPORTADO": "Importado", "SEM_MOVIMENTO": "Sem movimento"}


class ErroBanco(ValueError):
    pass


def _txt(valor, limite: int) -> str:
    return " ".join((valor or "").split())[:limite]


# --------------------------------------------------------------------------------------------- cadastro
def da_empresa(con: sqlite3.Connection, empresa: str, so_ativos: bool = False) -> List[Dict]:
    sql = "SELECT * FROM empresa_bancos WHERE empresa = ?" + (" AND ativo = 1" if so_ativos else "")
    return [dict(r) for r in con.execute(sql + " ORDER BY ativo DESC, nome COLLATE NOCASE", (empresa,))]


def historico(con: sqlite3.Connection, empresa: str) -> list:
    return con.execute("SELECT h.*, b.nome FROM empresa_bancos_historico h JOIN empresa_bancos b ON b.id = h.banco_id "
                       "WHERE h.empresa = ? ORDER BY h.id DESC", (empresa,)).fetchall()


def _hist(con, banco_id: int, empresa: str, quem: str, acao: str, detalhe: str, agora_txt: str) -> None:
    con.execute("INSERT INTO empresa_bancos_historico (banco_id, empresa, data_hora, usuario, acao, detalhe) "
                "VALUES (?, ?, ?, ?, ?, ?)", (banco_id, empresa, agora_txt, quem, acao, detalhe or None))


def _validar(con, empresa: str, campos: Dict, bid: Optional[int]) -> Dict:
    from . import lucros
    c = {"nome": _txt(campos.get("nome"), 60), "banco": _txt(campos.get("banco"), 60),
         "agencia_conta": _txt(campos.get("agencia_conta"), 40), "conta_contabil": _txt(campos.get("conta_contabil"), 12)}
    if len(c["nome"]) < 2:
        raise ErroBanco("Informe o nome da conta (ex.: Itaú CC 12345).")
    if c["conta_contabil"]:
        if not c["conta_contabil"].isdigit():
            raise ErroBanco("Conta contábil: use o código reduzido do ERP (só números).")
        motivo = lucros.checar_conta(con, empresa, c["conta_contabil"])
        if motivo:
            raise ErroBanco(f"Conta contábil {c['conta_contabil']}: {motivo}")
    dup = con.execute("SELECT id FROM empresa_bancos WHERE empresa = ? AND ativo = 1 AND nome = ? COLLATE NOCASE "
                      "AND id IS NOT ?", (empresa, c["nome"], bid)).fetchone()
    if dup:
        raise ErroBanco(f"Já existe uma conta ativa chamada \"{c['nome']}\" nesta empresa.")
    return c


def salvar(con: sqlite3.Connection, empresa: str, campos: Dict, quem: str, bid: Optional[int] = None,
           agora: Optional[dt.datetime] = None) -> Dict:
    """Inclui (bid=None) ou edita uma conta bancária. A transação é de quem chama."""
    agora_txt = db.agora_txt(agora)
    if bid is not None:
        antes = con.execute("SELECT * FROM empresa_bancos WHERE id = ? AND empresa = ?", (bid, empresa)).fetchone()
        if antes is None:
            raise ErroBanco("Conta bancária não encontrada.")
        if not antes["ativo"]:
            raise ErroBanco("Conta encerrada: reative antes de editar.")
    c = _validar(con, empresa, campos, bid)
    if bid is None:
        bid = con.execute("INSERT INTO empresa_bancos (empresa, nome, banco, agencia_conta, conta_contabil, criado_em, "
                          "criado_por) VALUES (?, ?, ?, ?, ?, ?, ?)",
                          (empresa, c["nome"], c["banco"] or None, c["agencia_conta"] or None,
                           c["conta_contabil"] or None, agora_txt, quem)).lastrowid
        _hist(con, bid, empresa, quem, "INCLUIU", _resumo(c), agora_txt)
    else:
        mud = [f"{k}: {antes[k] or '–'} → {c[k] or '–'}" for k in c if (antes[k] or "") != c[k]]
        if not mud:
            raise ErroBanco("Nada foi alterado.")
        con.execute("UPDATE empresa_bancos SET nome = ?, banco = ?, agencia_conta = ?, conta_contabil = ? WHERE id = ?",
                    (c["nome"], c["banco"] or None, c["agencia_conta"] or None, c["conta_contabil"] or None, bid))
        _hist(con, bid, empresa, quem, "EDITOU", "; ".join(mud), agora_txt)
    return dict(con.execute("SELECT * FROM empresa_bancos WHERE id = ?", (bid,)).fetchone())


def _resumo(c: Dict) -> str:
    return " · ".join(x for x in (c["nome"], c.get("banco"), c.get("agencia_conta"),
                                  f"conta {c['conta_contabil']}" if c.get("conta_contabil") else "") if x)


def mudar_situacao(con: sqlite3.Connection, empresa: str, bid: int, acao: str, quem: str, motivo: str = "",
                   agora: Optional[dt.datetime] = None) -> Dict:
    b = con.execute("SELECT * FROM empresa_bancos WHERE id = ? AND empresa = ?", (bid, empresa)).fetchone()
    if b is None:
        raise ErroBanco("Conta bancária não encontrada.")
    agora_txt, motivo = db.agora_txt(agora), _txt(motivo, 300)
    if acao == "ENCERRAR":
        if not b["ativo"]:
            raise ErroBanco("A conta já está encerrada.")
        con.execute("UPDATE empresa_bancos SET ativo = 0, encerrado_em = ?, encerrado_por = ?, motivo_encerramento = ? "
                    "WHERE id = ?", (agora_txt, quem, motivo or None, bid))
        _hist(con, bid, empresa, quem, "ENCERROU", motivo, agora_txt)
    elif acao == "REATIVAR":
        if b["ativo"]:
            raise ErroBanco("A conta já está ativa.")
        if con.execute("SELECT 1 FROM empresa_bancos WHERE empresa = ? AND ativo = 1 AND nome = ? COLLATE NOCASE",
                       (empresa, b["nome"])).fetchone():
            raise ErroBanco(f"Já existe outra conta ativa chamada \"{b['nome']}\".")
        con.execute("UPDATE empresa_bancos SET ativo = 1, encerrado_em = NULL, encerrado_por = NULL, "
                    "motivo_encerramento = NULL WHERE id = ?", (bid,))
        _hist(con, bid, empresa, quem, "REATIVOU", motivo, agora_txt)
    else:
        raise ErroBanco("Ação inválida.")
    return dict(con.execute("SELECT * FROM empresa_bancos WHERE id = ?", (bid,)).fetchone())


def sugestoes(con: sqlite3.Connection, empresa: str, hoje: Optional[dt.date] = None) -> List[Dict]:
    """Contas analíticas do plano nos grupos de bancos do Disponível (1.1.1.x com 'BANCO' na descrição) que ainda
    não estão cadastradas. Com Razão carregado, traz o nº de lançamentos dos últimos 12 meses."""
    grupos = [r["classificacao"] for r in con.execute(
        "SELECT classificacao FROM planos_contas WHERE empresa = ? AND analitica = 0 AND classificacao LIKE '1.1.1.%' "
        "AND UPPER(descricao) LIKE '%BANCO%'", (empresa,))]
    if not grupos:
        return []
    usadas = {r["conta_contabil"] for r in con.execute(
        "SELECT conta_contabil FROM empresa_bancos WHERE empresa = ? AND conta_contabil IS NOT NULL", (empresa,))}
    saida = []
    for r in con.execute("SELECT codigo, classificacao, descricao FROM planos_contas WHERE empresa = ? AND analitica = 1 "
                         "ORDER BY classificacao", (empresa,)):
        if r["codigo"] in usadas or not any(r["classificacao"].startswith(gr + ".") for gr in grupos):
            continue
        saida.append({"codigo": r["codigo"], "classificacao": r["classificacao"], "descricao": r["descricao"],
                      "movimentos": None})
    if saida and con.execute("SELECT 1 FROM lancamentos_contabeis WHERE cnpj = ? LIMIT 1", (empresa,)).fetchone():
        desde = ((hoje or dt.date.today()) - dt.timedelta(days=366)).strftime("%Y-%m")
        for s in saida:
            s["movimentos"] = con.execute(
                "SELECT COUNT(*) FROM lancamentos_contabeis WHERE cnpj = ? AND competencia >= ? AND (debito = ? OR "
                "credito = ?)", (empresa, desde, int(s["codigo"]), int(s["codigo"]))).fetchone()[0]
    return saida


# --------------------------------------------------------------------------------------------- etapa
def da_etapa(con: sqlite3.Connection, etapa, empresa: str) -> Dict:
    """Lista da etapa: pendente = bancos ativos (marcados ou não) + marcados de contas já encerradas;
    etapa encerrada = só o que foi marcado."""
    marcados = {r["banco_id"]: dict(r) for r in con.execute(
        "SELECT * FROM tarefa_etapa_bancos WHERE etapa_id = ? ORDER BY id", (etapa["id"],))}
    itens = []
    if etapa["situacao"] == "PENDENTE":
        for b in da_empresa(con, empresa, so_ativos=True):
            itens.append({"banco": b, "marca": marcados.pop(b["id"], None)})
    for bid, m in marcados.items():
        b = con.execute("SELECT * FROM empresa_bancos WHERE id = ?", (bid,)).fetchone()
        itens.append({"banco": dict(b) if b else {"id": bid, "nome": m["nome"], "ativo": 0}, "marca": m})
    pend = [i for i in itens if i["marca"] is None]
    return {"itens": itens, "pendentes": len(pend), "total": len(itens), "feitos": len(itens) - len(pend),
            "nomes_pendentes": [i["banco"]["nome"] for i in pend]}


def pendentes(con: sqlite3.Connection, etapa_id: int, empresa: str) -> List[str]:
    return [r["nome"] for r in con.execute(
        "SELECT b.nome FROM empresa_bancos b WHERE b.empresa = ? AND b.ativo = 1 AND NOT EXISTS (SELECT 1 FROM "
        "tarefa_etapa_bancos x WHERE x.etapa_id = ? AND x.banco_id = b.id) ORDER BY b.nome COLLATE NOCASE",
        (empresa, etapa_id))]


def marcar(con: sqlite3.Connection, t: Dict, etapa_id: int, banco_id: int, acao: str, usuario, obs: str = "",
           agora: Optional[dt.datetime] = None) -> str:
    """Marca/desfaz um banco na etapa; marcar o último pendente conclui a etapa. Transação de quem chama."""
    from . import etapas
    if not t["empresa_ativa"]:
        raise ErroBanco("Empresa desativada: a tarefa é somente leitura.")
    if not etapas.pode_mexer(t, usuario):
        raise ErroBanco("Só o responsável pela empresa (ou o Admin) marca os bancos, com a tarefa aberta.")
    e = con.execute("SELECT * FROM tarefa_etapas WHERE id = ? AND tarefa_id = ?", (etapa_id, t["id"])).fetchone()
    if e is None or not e["bancos"]:
        raise ErroBanco("Esta etapa não tem controle por banco.")
    if e["situacao"] != "PENDENTE":
        raise ErroBanco("A etapa já foi encerrada: volte-a para pendente (↺) para mexer nos bancos.")
    b = con.execute("SELECT * FROM empresa_bancos WHERE id = ? AND empresa = ?", (banco_id, t["empresa"])).fetchone()
    if b is None:
        raise ErroBanco("Conta bancária não encontrada.")
    atual = con.execute("SELECT * FROM tarefa_etapa_bancos WHERE etapa_id = ? AND banco_id = ?",
                        (etapa_id, banco_id)).fetchone()
    agora_txt, quem, obs = db.agora_txt(agora), usuario["nome"], _txt(obs, 300)
    if acao == "DESFAZER":
        if atual is None:
            raise ErroBanco("Este banco ainda não foi marcado.")
        con.execute("DELETE FROM tarefa_etapa_bancos WHERE id = ?", (atual["id"],))
        detalhe, msg = f"{b['nome']}: voltou para pendente", f"{b['nome']} voltou para pendente."
    elif acao in SITUACOES:
        if not b["ativo"]:
            raise ErroBanco("Conta encerrada: reative na ficha da empresa para marcar.")
        if atual is not None and atual["situacao"] == acao:
            raise ErroBanco("O banco já está nessa situação.")
        if atual is not None:
            con.execute("UPDATE tarefa_etapa_bancos SET situacao = ?, obs = ?, por = ?, em = ? WHERE id = ?",
                        (acao, obs or None, quem, agora_txt, atual["id"]))
        else:
            con.execute("INSERT INTO tarefa_etapa_bancos (etapa_id, banco_id, nome, situacao, obs, por, em) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (etapa_id, banco_id, b["nome"], acao, obs or None, quem, agora_txt))
        detalhe = f"{b['nome']}: {SITUACOES[acao].lower()}" + (f" – {obs}" if obs else "")
        msg = f"{b['nome']}: {SITUACOES[acao].lower()}."
    else:
        raise ErroBanco("Ação inválida.")
    con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                (t["id"], agora_txt, quem, "BANCO_EXTRATO", f"{e['ordem']}. {e['nome']} – {detalhe}"))
    if acao != "DESFAZER" and not pendentes(con, etapa_id, t["empresa"]):
        try:
            etapas.executar(con, t, etapa_id, "CONCLUIR", usuario, "todos os bancos conferidos", agora)
            msg += " Todos os bancos conferidos: etapa concluída."
        except etapas.ErroEtapa as exc:   # ex.: etapa aguardando o Fiscal
            msg += f" Todos os bancos conferidos, mas a etapa não foi concluída: {exc}"
    return msg
