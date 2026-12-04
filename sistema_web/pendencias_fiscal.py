"""Pendência "Aguardando Fiscal" (03/12/2026, pedido do usuário): o Contábil sinaliza, numa etapa da tarefa da
empresa, que depende de uma entrega do Fiscal e descreve exatamente o que o Fiscal precisa fazer.

Decisões do usuário (03/12/2026):
- Abre quem marca as etapas (responsável da carteira do Contábil ou Admin, tarefa aberta), em QUALQUER etapa
  pendente; descrição obrigatória. Uma pendência ABERTA por etapa (depois de encerrada, pode abrir outra).
- BLOQUEIA a etapa: enquanto aberta, a etapa não é concluída nem marcada "não se aplica" (logo a tarefa não fecha).
- Destinatário = responsável ATUAL da empresa na carteira do Fiscal (acompanha a carteira). Sem responsável: fica na
  fila do Fiscal (todo o setor vê e pode responder) e os Admins e coordenadores do Fiscal são avisados.
- O Fiscal LIBERA (comentário opcional) ou RECUSA (motivo obrigatório); os dois destravam a etapa e avisam o Contábil.
- Cancelam (motivo obrigatório): quem abriu, o responsável atual da tarefa do Contábil e o Admin.
- Avisos: sino (notificações) + mensagem direta no Chat, enviada em nome de quem fez a ação.
- Convive com o "aguardando Fiscal" automático (libera_setores / etapas [Fiscal]), que continua só avisando.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Dict, List, Optional

from . import auth, db

SITUACOES = {"ABERTA": "Aguardando Fiscal", "LIBERADA": "Liberada pelo Fiscal", "RECUSADA": "Recusada pelo Fiscal",
             "CANCELADA": "Cancelada"}
ACOES_EV = {"ABRIU": "Abriu", "LIBEROU": "Liberou", "RECUSOU": "Recusou", "CANCELOU": "Cancelou"}
DIAS_AVISO = 7            # resposta/cancelamento aparece no sino por até 7 dias
MIN_DESCRICAO = 10


class ErroPendencia(ValueError):
    pass


def _admin(u) -> bool:
    return u["perfil"] == auth.ADMIN


def coordena(u, dep: str) -> bool:
    """Mesma regra de app.pode_coordenar: Admin ou coordenador do próprio setor."""
    return _admin(u) or (bool(u["coordenador"]) and u["departamento"] == dep)


def _texto(txt: str, limite: int = 1000) -> str:
    return " ".join((txt or "").split())[:limite]


_SQL = ("SELECT p.*, t.responsavel_id tarefa_resp_id, t.status tarefa_status, m.nome obrigacao, "
        "e.nome empresa_nome, e.apelido, e.ativa empresa_ativa, k.usuario_id fiscal_id, uf.nome fiscal_nome "
        "FROM pendencias_fiscal p JOIN tarefas t ON t.id = p.tarefa_id "
        "JOIN modelos_obrigacao m ON m.id = t.modelo_id JOIN empresas e ON e.cnpj = p.empresa "
        "LEFT JOIN carteira k ON k.empresa = p.empresa AND k.departamento = 'FISCAL' "
        "AND k.usuario_id IN (SELECT id FROM usuarios WHERE ativo = 1 AND excluido_em IS NULL) "
        "LEFT JOIN usuarios uf ON uf.id = k.usuario_id")


def _dic(r) -> Dict:
    d = dict(r)
    d["empresa_rotulo"] = d["apelido"] or d["empresa_nome"]
    d["situacao_rotulo"] = SITUACOES[d["situacao"]]
    d["com_quem"] = d["fiscal_nome"] or "fila do Fiscal (sem responsável)"
    return d


def obter(con: sqlite3.Connection, pid: int) -> Optional[Dict]:
    r = con.execute(_SQL + " WHERE p.id = ?", (pid,)).fetchone()
    return _dic(r) if r else None


def responsavel_fiscal(con: sqlite3.Connection, empresa: str):
    return con.execute("SELECT u.id, u.nome FROM carteira k JOIN usuarios u ON u.id = k.usuario_id WHERE k.empresa = ? "
                       "AND k.departamento = 'FISCAL' AND u.ativo = 1 AND u.excluido_em IS NULL", (empresa,)).fetchone()


def _avisados_sem_responsavel(con: sqlite3.Connection) -> List[int]:
    """Sem responsável no Fiscal: Admins e coordenadores do Fiscal."""
    return [r["id"] for r in con.execute(
        "SELECT id FROM usuarios WHERE ativo = 1 AND excluido_em IS NULL AND (perfil = ? OR "
        "(coordenador = 1 AND departamento = 'FISCAL'))", (auth.ADMIN,))]


# --------------------------------------------------------------------------------------------- permissões
def pode_responder(p: Dict, u) -> bool:
    if p["situacao"] != "ABERTA" or not p["empresa_ativa"]:
        return False
    if coordena(u, "FISCAL"):
        return True
    if u["departamento"] != "FISCAL":
        return False
    return p["fiscal_id"] is None or p["fiscal_id"] == u["id"]   # sem responsável: fila do setor


def pode_cancelar(p: Dict, u) -> bool:
    if p["situacao"] != "ABERTA" or not p["empresa_ativa"]:
        return False
    return _admin(u) or u["id"] in (p["solicitante_id"], p["tarefa_resp_id"])


def pode_ver(p: Dict, u) -> bool:
    if _admin(u) or coordena(u, "FISCAL") or coordena(u, "CONTABIL"):
        return True
    if u["departamento"] == "FISCAL":
        return p["fiscal_id"] in (None, u["id"]) or p["resolvida_por_id"] == u["id"] or p["destinatario_id"] == u["id"]
    if u["departamento"] == "CONTABIL":
        return u["id"] in (p["solicitante_id"], p["tarefa_resp_id"])
    return False


# --------------------------------------------------------------------------------------------- chat
def _chat(con: sqlite3.Connection, autor, destinos, texto: str, agora_txt: str) -> int:
    """Mensagem direta no Chat, em nome de quem fez a ação (dentro da transação de quem chama)."""
    n = 0
    for dest in dict.fromkeys(d for d in destinos if d and d != autor["id"]):
        if not con.execute("SELECT 1 FROM usuarios WHERE id = ? AND ativo = 1 AND excluido_em IS NULL",
                           (dest,)).fetchone():
            continue
        a, b = sorted((autor["id"], dest))
        r = con.execute("SELECT id FROM chat_conversas WHERE chave = ?", (f"{a}-{b}",)).fetchone()
        if r:
            cid = r["id"]
        else:
            cid = con.execute("INSERT INTO chat_conversas (tipo, chave, criado_em, criado_por) VALUES ('DIRETA', ?, ?, ?)",
                              (f"{a}-{b}", agora_txt, autor["id"])).lastrowid
            for uid in (a, b):
                con.execute("INSERT INTO chat_membros (conversa_id, usuario_id, entrou_em) VALUES (?, ?, ?)",
                            (cid, uid, agora_txt))
        mid = con.execute("INSERT INTO chat_mensagens (conversa_id, autor_id, texto, criado_em) VALUES (?, ?, ?, ?)",
                          (cid, autor["id"], texto, agora_txt)).lastrowid
        con.execute("UPDATE chat_conversas SET ultima_msg_id = ? WHERE id = ?", (mid, cid))
        con.execute("UPDATE chat_membros SET lida_id = ?, entregue_id = ? WHERE conversa_id = ? AND usuario_id = ?",
                    (mid, mid, cid, autor["id"]))
        n += 1
    return n


def _comp_br(comp: str) -> str:
    return f"{comp[5:7]}/{comp[:4]}"


# --------------------------------------------------------------------------------------------- ações
def _evento(con, pid: int, u, acao: str, texto: str, agora_txt: str) -> None:
    con.execute("INSERT INTO pendencia_fiscal_eventos (pendencia_id, data_hora, usuario_id, usuario, acao, texto) "
                "VALUES (?, ?, ?, ?, ?, ?)", (pid, agora_txt, u["id"], u["nome"], acao, texto or None))


def _evento_tarefa(con, tid: int, u, acao: str, detalhe: str, agora_txt: str) -> None:
    con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                (tid, agora_txt, u["nome"], acao, detalhe))


def abrir(con: sqlite3.Connection, t: Dict, etapa_id: int, descricao: str, u,
          agora: Optional[dt.datetime] = None) -> Dict:
    """Abre a pendência (a transação é de quem chama). Devolve a pendência gravada."""
    from . import etapas
    if t["departamento"] != "CONTABIL":
        raise ErroPendencia("A pendência \"Aguardando Fiscal\" é aberta nas etapas das tarefas do Contábil.")
    if not t["empresa_ativa"]:
        raise ErroPendencia("Empresa desativada: a tarefa é somente leitura.")
    if not etapas.pode_mexer(t, u):
        raise ErroPendencia("Só o responsável pela empresa (ou o Admin) sinaliza etapas, com a tarefa aberta.")
    e = con.execute("SELECT * FROM tarefa_etapas WHERE id = ? AND tarefa_id = ?", (etapa_id, t["id"])).fetchone()
    if e is None:
        raise ErroPendencia("Etapa não encontrada.")
    if not e["pede_fiscal"]:
        raise ErroPendencia("Esta etapa não pede ação ao Fiscal (marca [Pede Fiscal] no modelo).")
    if e["situacao"] != "PENDENTE":
        raise ErroPendencia("Só etapas pendentes podem aguardar o Fiscal.")
    if con.execute("SELECT 1 FROM pendencias_fiscal WHERE etapa_id = ? AND situacao = 'ABERTA'", (etapa_id,)).fetchone():
        raise ErroPendencia("Esta etapa já está aguardando o Fiscal.")
    emp = con.execute("SELECT setor_fiscal FROM empresas WHERE cnpj = ?", (t["empresa"],)).fetchone()
    if not emp or not emp["setor_fiscal"]:
        raise ErroPendencia("Esta empresa não é atendida pelo Fiscal (ficha da empresa).")
    descricao = _texto(descricao)
    if len(descricao) < MIN_DESCRICAO:
        raise ErroPendencia(f"Descreva o que o Fiscal precisa fazer (mínimo {MIN_DESCRICAO} caracteres).")
    agora_txt = db.agora_txt(agora)
    resp = responsavel_fiscal(con, t["empresa"])
    pid = con.execute(
        "INSERT INTO pendencias_fiscal (tarefa_id, etapa_id, empresa, competencia, etapa_nome, descricao, solicitante_id, "
        "solicitante, destinatario_id, aberta_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (t["id"], etapa_id, t["empresa"], t["competencia"], e["nome"], descricao, u["id"], u["nome"],
         resp["id"] if resp else None, agora_txt)).lastrowid
    para = resp["nome"] if resp else "fila do Fiscal (sem responsável)"
    _evento(con, pid, u, "ABRIU", f"para {para}: {descricao}", agora_txt)
    _evento_tarefa(con, t["id"], u, "PEND_FISCAL_ABRIU", f"{e['ordem']}. {e['nome']} – para {para}: {descricao}",
                   agora_txt)
    empresa = t.get("apelido") or t.get("empresa_nome") or t["empresa"]
    _chat(con, u, [resp["id"]] if resp else _avisados_sem_responsavel(con),
          f"⏳ Aguardando Fiscal\nEmpresa: {empresa} ({_comp_br(t['competencia'])})\nEtapa bloqueada: {e['nome']}\n"
          f"Solicitante: {u['nome']}\nPendência: {descricao}\n"
          f"Para liberar ou recusar: Dep. Fiscal > Pendências Contábil × Fiscal."
          + ("" if resp else "\n(A empresa está sem responsável na carteira do Fiscal.)"), agora_txt)
    return obter(con, pid)


def responder(con: sqlite3.Connection, pid: int, acao: str, texto: str, u,
              agora: Optional[dt.datetime] = None) -> Dict:
    p = obter(con, pid)
    if p is None:
        raise ErroPendencia("Pendência não encontrada.")
    if p["situacao"] != "ABERTA":
        raise ErroPendencia("Esta pendência já foi encerrada.")
    if not pode_responder(p, u):
        raise ErroPendencia("Só o responsável pela empresa no Fiscal (ou o coordenador/Admin) responde a pendência.")
    novo = {"LIBERAR": "LIBERADA", "RECUSAR": "RECUSADA"}.get(acao)
    if novo is None:
        raise ErroPendencia("Ação inválida.")
    texto = _texto(texto)
    if novo == "RECUSADA" and len(texto) < 5:
        raise ErroPendencia("Informe o motivo da recusa.")
    return _encerrar(con, p, novo, texto, u, agora)


def cancelar(con: sqlite3.Connection, pid: int, motivo: str, u, agora: Optional[dt.datetime] = None) -> Dict:
    p = obter(con, pid)
    if p is None:
        raise ErroPendencia("Pendência não encontrada.")
    if p["situacao"] != "ABERTA":
        raise ErroPendencia("Esta pendência já foi encerrada.")
    if not pode_cancelar(p, u):
        raise ErroPendencia("Só quem abriu, o responsável pela tarefa ou o Admin cancela a pendência.")
    motivo = _texto(motivo)
    if len(motivo) < 5:
        raise ErroPendencia("Informe o motivo do cancelamento.")
    return _encerrar(con, p, "CANCELADA", motivo, u, agora)


def _encerrar(con, p: Dict, novo: str, texto: str, u, agora) -> Dict:
    agora_txt = db.agora_txt(agora)
    con.execute("UPDATE pendencias_fiscal SET situacao = ?, resolvida_em = ?, resolvida_por_id = ?, resolvida_por = ?, "
                "resposta = ? WHERE id = ? AND situacao = 'ABERTA'",
                (novo, agora_txt, u["id"], u["nome"], texto or None, p["id"]))
    acao = {"LIBERADA": "LIBEROU", "RECUSADA": "RECUSOU", "CANCELADA": "CANCELOU"}[novo]
    _evento(con, p["id"], u, acao, texto, agora_txt)
    e = con.execute("SELECT ordem FROM tarefa_etapas WHERE id = ?", (p["etapa_id"],)).fetchone()
    _evento_tarefa(con, p["tarefa_id"], u, "PEND_FISCAL_" + acao,
                   f"{e['ordem'] if e else '?'}. {p['etapa_nome']}" + (f" – {texto}" if texto else ""), agora_txt)
    cab = f"Empresa: {p['empresa_rotulo']} ({_comp_br(p['competencia'])})\nEtapa: {p['etapa_nome']}\n" \
          f"Pendência: {p['descricao']}\n"
    if novo == "CANCELADA":
        destinos = [p["fiscal_id"]] if p["fiscal_id"] else _avisados_sem_responsavel(con)
        destinos += [p["solicitante_id"]]
        _chat(con, u, destinos, f"✖ Pendência cancelada por {u['nome']}\n{cab}Motivo: {texto}", agora_txt)
    else:
        verbo = "✔ Fiscal liberou" if novo == "LIBERADA" else "↩ Fiscal recusou"
        _chat(con, u, [p["solicitante_id"], p["tarefa_resp_id"]],
              f"{verbo} – {u['nome']}\n{cab}" + (f"{'Resposta' if novo == 'LIBERADA' else 'Motivo'}: {texto}\n" if texto
                                                 else "") + "A etapa foi destravada.", agora_txt)
    return obter(con, p["id"])


# --------------------------------------------------------------------------------------------- consultas
def abertas_por_etapa(con: sqlite3.Connection, tarefa_id: int) -> Dict[int, Dict]:
    return {p["etapa_id"]: p for p in (_dic(r) for r in con.execute(
        _SQL + " WHERE p.tarefa_id = ? AND p.situacao = 'ABERTA'", (tarefa_id,)))}


def ultima_encerrada_por_etapa(con: sqlite3.Connection, tarefa_id: int) -> Dict[int, Dict]:
    saida: Dict[int, Dict] = {}
    for r in con.execute(_SQL + " WHERE p.tarefa_id = ? AND p.situacao <> 'ABERTA' ORDER BY p.id", (tarefa_id,)):
        saida[r["etapa_id"]] = _dic(r)
    return saida


def tem_aberta(con: sqlite3.Connection, tarefa_id: int, etapa_id: Optional[int] = None) -> bool:
    sql, args = "SELECT 1 FROM pendencias_fiscal WHERE tarefa_id = ? AND situacao = 'ABERTA'", [tarefa_id]
    if etapa_id is not None:
        sql += " AND etapa_id = ?"
        args.append(etapa_id)
    return con.execute(sql, args).fetchone() is not None


def listar(con: sqlite3.Connection, u, situacao: str = "ABERTAS", competencia: str = "", empresa: str = "",
           busca: str = "", historico: bool = False) -> List[Dict]:
    """Pendências que o usuário pode ver. historico=True inclui empresas desativadas (ficha, Admin/coord.)."""
    sql, args = _SQL + " WHERE 1 = 1", []
    if not historico:
        sql += " AND e.ativa = 1"
    if situacao == "ABERTAS":
        sql += " AND p.situacao = 'ABERTA'"
    elif situacao == "ENCERRADAS":
        sql += " AND p.situacao <> 'ABERTA'"
    if competencia:
        sql += " AND p.competencia = ?"
        args.append(competencia)
    if empresa:
        sql += " AND p.empresa = ?"
        args.append(empresa)
    lista = [p for p in (_dic(r) for r in con.execute(
        sql + " ORDER BY p.situacao <> 'ABERTA', CASE WHEN p.situacao = 'ABERTA' THEN p.aberta_em END, "
              "p.resolvida_em DESC, p.id DESC", args)) if pode_ver(p, u)]
    b = (busca or "").strip().lower()
    if b:
        lista = [p for p in lista if b in p["empresa_rotulo"].lower() or b in (p["empresa_nome"] or "").lower()
                 or b in p["empresa"] or b in p["etapa_nome"].lower() or b in p["descricao"].lower()]
    return lista


def eventos(con: sqlite3.Connection, pid: int) -> list:
    return con.execute("SELECT * FROM pendencia_fiscal_eventos WHERE pendencia_id = ? ORDER BY id", (pid,)).fetchall()


def contagem_abertas(con: sqlite3.Connection, u) -> Dict[str, int]:
    """Para o painel e Minhas tarefas: 'para_mim' (Fiscal responde) e 'minhas' (abertas por mim / minhas tarefas)."""
    abertas = listar(con, u)
    return {"para_mim": sum(pode_responder(p, u) for p in abertas),
            "minhas": sum(u["id"] in (p["solicitante_id"], p["tarefa_resp_id"]) for p in abertas),
            "total": len(abertas)}


# --------------------------------------------------------------------------------------------- sino
def notificacoes(con: sqlite3.Connection, u, agora: dt.datetime) -> List[Dict]:
    itens: List[Dict] = []
    avisa_fila = _admin(u) or (bool(u["coordenador"]) and u["departamento"] == "FISCAL")
    for r in con.execute(_SQL + " WHERE p.situacao = 'ABERTA' AND e.ativa = 1 AND p.solicitante_id IS NOT ? "
                                "AND (k.usuario_id = ? OR (k.usuario_id IS NULL AND ?)) ORDER BY p.id",
                         (u["id"], u["id"], 1 if avisa_fila else 0)):
        p = _dic(r)
        itens.append({"tipo": "evento", "chave": f"pendfis:{p['id']}:{p['fiscal_id'] or 0}",
                      "url": f"/pendencias-fiscal#pend-{p['id']}",
                      "texto": f"Contábil aguarda o Fiscal{'' if p['fiscal_id'] else ' (sem responsável)'} · "
                               f"Empresa: {p['empresa_rotulo']} ({_comp_br(p['competencia'])}) · "
                               f"Etapa bloqueada: {p['etapa_nome']} · Solicitante: {p['solicitante']} · "
                               f"Pendência: {p['descricao']}"})
    desde = db.agora_txt(agora - dt.timedelta(days=DIAS_AVISO))
    for r in con.execute(_SQL + " WHERE p.situacao IN ('LIBERADA', 'RECUSADA') AND p.resolvida_em >= ? AND e.ativa = 1 "
                                "AND p.resolvida_por_id IS NOT ? AND (p.solicitante_id = ? OR t.responsavel_id = ?)",
                         (desde, u["id"], u["id"], u["id"])):
        p = _dic(r)
        verbo = "liberou" if p["situacao"] == "LIBERADA" else "recusou"
        itens.append({"tipo": "evento", "chave": f"pendfis-resp:{p['id']}", "url_tarefa": p["tarefa_id"],
                      "texto": f"Fiscal {verbo} ({p['resolvida_por']}): {p['empresa_rotulo']} – {p['etapa_nome']} "
                               f"({_comp_br(p['competencia'])})" + (f" · {p['resposta']}" if p["resposta"] else "")
                               + " · etapa destravada"})
    for r in con.execute(_SQL + " WHERE p.situacao = 'CANCELADA' AND p.resolvida_em >= ? AND e.ativa = 1 "
                                "AND p.resolvida_por_id IS NOT ? AND (k.usuario_id = ? OR (k.usuario_id IS NULL AND ?))",
                         (desde, u["id"], u["id"], 1 if avisa_fila else 0)):
        p = _dic(r)
        itens.append({"tipo": "evento", "chave": f"pendfis-canc:{p['id']}", "url": f"/pendencias-fiscal?situacao=ENCERRADAS#pend-{p['id']}",
                      "texto": f"Pendência cancelada por {p['resolvida_por']}: {p['empresa_rotulo']} – "
                               f"{p['etapa_nome']} ({_comp_br(p['competencia'])}) · {p['resposta']}"})
    return itens
