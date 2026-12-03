"""v2.1 etapa 2 - Tarefas por empresa e competência.

Regras (aprovadas com o usuário em 23/11/2026):
- As tarefas nascem dos modelos de obrigação ativos, para cada empresa ativa atendida pelo setor e do regime do
  modelo (modelo sem regime = todos). Mensal: toda competência; trimestral: 03, 06, 09 e 12; anual: o mês do modelo.
- A geração é automática (competência = mês anterior ao atual) e não duplica; o Admin pode gerar outra competência.
- Prazo = dia do modelo no N-ésimo mês após a competência (limitado ao último dia do mês). Se não for dia útil
  (fim de semana ou feriado cadastrado), mantém, antecipa ou adia conforme o modelo. Prazo legal não é presumido.
- Responsável = carteira da empresa no setor; muda junto com a carteira enquanto a tarefa estiver aberta.
- Fluxo: Pendente -> Em andamento -> Em revisão -> Concluída; o revisor pode Devolver (motivo obrigatório).
  Revisa qualquer colega do setor (ou Admin), nunca o próprio responsável. Revisão obrigatória, exceto nos modelos com
  revisão opcional (esteira do Contábil, 25/11/2026), em que o responsável pode concluir direto.
- Tarefa de modelo "aguarda Fiscal" fica "aguardando Fiscal" até as tarefas do Fiscal que liberam (ex.: Lançamento
  de NF) da mesma empresa e competência estarem concluídas. Pode ser iniciada antes, com o aviso visível.
"""
from __future__ import annotations

import calendar
import datetime as dt
import sqlite3
from typing import Dict, List, Optional

from . import auth, carteira, db, etapas, fechamento, perfil_fiscal

STATUS = {"PENDENTE": "Pendente", "ANDAMENTO": "Em andamento", "REVISAO": "Em revisão", "DEVOLVIDA": "Devolvida",
          "CONCLUIDA": "Concluída"}
ACOES = {"CRIADA": "Criada", "INICIOU": "Iniciou", "ENVIOU_REVISAO": "Enviou para revisão",
         "ASSUMIU_REVISAO": "Assumiu a revisão", "APROVOU": "Aprovou", "DEVOLVEU": "Devolveu", "COMENTOU": "Comentou",
         "RESPONSAVEL": "Responsável alterado", "REVISOR": "Revisor alterado", "REABRIU": "Reabriu", "CONCLUIU": "Concluiu sem revisão",
         "ETAPA_CONCLUIDA": "Concluiu a etapa", "ETAPA_NAO_APLICA": "Etapa não se aplica",
         "ETAPA_DESFEITA": "Voltou a etapa para pendente", "NAO_APLICA": "Não se aplica nesta competência",
         "VOLTOU_APLICA": "Voltou a valer nesta competência", "COMPROVANTE": "Anexou comprovante",
         "COMPROVANTE_REMOVIDO": "Removeu comprovante", "ARQUIVADA": "Arquivada",
         "PEND_FISCAL_ABRIU": "Etapa aguardando o Fiscal", "PEND_FISCAL_LIBEROU": "Fiscal liberou a etapa",
         "PEND_FISCAL_RECUSOU": "Fiscal recusou a pendência", "PEND_FISCAL_CANCELOU": "Cancelou a pendência do Fiscal",
         "BANCO_EXTRATO": "Conferência de banco"}
ABERTAS = ("PENDENTE", "ANDAMENTO", "REVISAO", "DEVOLVIDA")
AVISO_EXPIRA = 5          # dias antes de o comprovante (guardado 1 mês) ser apagado: aviso no sino


class ErroTarefa(ValueError):
    pass


# --------------------------------------------------------------------------------------------- competência e prazo
def competencia_padrao(hoje: dt.date) -> str:
    """Competência em trabalho: o mês anterior ao atual."""
    primeiro = hoje.replace(day=1) - dt.timedelta(days=1)
    return f"{primeiro:%Y-%m}"


def competencia_em_trabalho(con: sqlite3.Connection, hoje: dt.date) -> str:
    """Mês anterior ao atual, ou a competência inicial escolhida pelo Admin se for posterior (implantação)."""
    base = competencia_padrao(hoje)
    inicio = db.ler_parametro(con, "tarefas_inicio") or ""
    return max(base, inicio) if inicio else base


def validar_competencia(comp: str) -> str:
    try:
        d = dt.datetime.strptime(comp, "%Y-%m")
    except (TypeError, ValueError):
        raise ErroTarefa("Competência inválida (use AAAA-MM).") from None
    if not 2000 <= d.year <= 2100:
        raise ErroTarefa("Competência fora do intervalo.")
    return f"{d:%Y-%m}"


def comp_br(comp: str) -> str:
    return f"{comp[5:7]}/{comp[:4]}" if comp and len(comp) == 7 else (comp or "")


def somar_meses(comp: str, n: int) -> tuple:
    ano, mes = int(comp[:4]), int(comp[5:7]) + n
    ano += (mes - 1) // 12
    mes = (mes - 1) % 12 + 1
    return ano, mes


def feriados(con: sqlite3.Connection) -> set:
    """Feriados nacionais (os estaduais/municipais entram só nas obrigações dessa esfera, via perfil_fiscal)."""
    return {r["data"] for r in con.execute("SELECT data FROM feriados WHERE uf = ''")}


def dia_util(d: dt.date, fer: set) -> bool:
    return d.weekday() < 5 and d.isoformat() not in fer


def calcular_prazo(modelo, comp: str, fer: set) -> Optional[str]:
    if not modelo["dia_prazo"]:
        return None
    ano, mes = somar_meses(comp, modelo["meses_apos"] or 0)
    d = dt.date(ano, mes, min(modelo["dia_prazo"], calendar.monthrange(ano, mes)[1]))
    passo = {"ANTECIPAR": -1, "POSTERGAR": 1}.get(modelo["dia_nao_util"])
    if passo:
        for _ in range(15):
            if dia_util(d, fer):
                break
            d += dt.timedelta(days=passo)
    return d.isoformat()


def aplica_na_competencia(modelo, comp: str) -> bool:
    mes = int(comp[5:7])
    if modelo["periodicidade"] == "TRIMESTRAL":
        return mes in (3, 6, 9, 12)
    if modelo["periodicidade"] == "ANUAL":
        return mes == modelo["mes_anual"]
    return True


# --------------------------------------------------------------------------------------------- geração
def gerar(con: sqlite3.Connection, comp: str, quem: str = "sistema", agora: Optional[dt.datetime] = None) -> Dict:
    """Cria as tarefas que faltam na competência (idempotente). Devolve {'criadas': n, 'sem_responsavel': n}.

    Quem recebe: empresa ativa atendida pelo setor, no perfil do modelo (regime, local, característica) e na vigência;
    o ajuste manual da empresa (sempre/nunca gerar) prevalece. Obrigação condicional marcada "não se aplica" na
    competência anterior já nasce assim (herdada; o responsável pode desfazer)."""
    comp = validar_competencia(comp)
    agora_txt = db.agora_txt(agora)
    cal = perfil_fiscal.Calendario(con)
    ajs = perfil_fiscal.ajustes(con)
    resp = {(r["empresa"], r["departamento"]): r["usuario_id"] for r in con.execute("SELECT * FROM carteira")}
    modelos = [m for m in carteira.modelos(con, so_ativos=True)
               if m["papel"] != "ETAPA" and aplica_na_competencia(m, comp) and perfil_fiscal.na_vigencia(m, comp)]
    empresas_l = con.execute("SELECT * FROM empresas WHERE ativa = 1").fetchall()
    criadas = sem = 0
    con.execute("BEGIN IMMEDIATE")
    try:
        for m in modelos:
            campo = carteira.SETORES[m["departamento"]][0]
            if m["papel"] == "FECHAMENTO":
                c, s_ = _gerar_fechamento(con, m, comp, [e for e in empresas_l if e[campo]], cal, ajs, resp, quem,
                                          agora_txt)
                criadas, sem = criadas + c, sem + s_
                continue
            for e in empresas_l:
                if not e[campo]:
                    continue
                aj = ajs.get((e["cnpj"], m["id"]))
                gera, _ = perfil_fiscal.decidir(m, e, comp, aj)
                if not gera:
                    continue
                fer = cal.para(m["esfera"], e["uf"], e["municipio"])
                venc, prazo = perfil_fiscal.datas(m, comp, fer, aj["dia_proprio"] if aj else None)
                r = resp.get((e["cnpj"], m["departamento"]))
                cur = con.execute("INSERT OR IGNORE INTO tarefas (empresa, modelo_id, departamento, competencia, prazo, "
                                  "vencimento, responsavel_id, criada_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                                  (e["cnpj"], m["id"], m["departamento"], comp, prazo,
                                   venc if m["margem_dias"] else None, r, agora_txt))
                if cur.rowcount:
                    criadas += 1
                    tid = cur.lastrowid
                    etapas.copiar_para_tarefa(con, tid, m["id"], e["cnpj"], comp)
                    sem += r is None
                    con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) "
                                "VALUES (?, ?, ?, 'CRIADA', ?)", (tid, agora_txt, quem, f"competência {comp_br(comp)}"))
                    if m["condicional"]:
                        ant = con.execute("SELECT competencia, nao_se_aplica FROM tarefas WHERE empresa = ? AND "
                                          "modelo_id = ? AND competencia < ? ORDER BY competencia DESC LIMIT 1",
                                          (e["cnpj"], m["id"], comp)).fetchone()
                        if ant and ant["nao_se_aplica"]:
                            con.execute("UPDATE tarefas SET status = 'CONCLUIDA', nao_se_aplica = 1, concluida_em = ? "
                                        "WHERE id = ?", (agora_txt, tid))
                            con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) "
                                        "VALUES (?, ?, ?, 'NAO_APLICA', ?)", (tid, agora_txt, quem,
                                        f"herdado de {comp_br(ant['competencia'])}"))
            etapas.completar_abertas(con, m["id"])   # abertas que nasceram sem etapas (ex.: versão anterior)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return {"criadas": criadas, "sem_responsavel": sem, "competencia": comp}


def _gerar_fechamento(con, m, comp, empresas_l, cal, ajs, resp, quem, agora_txt) -> tuple:
    """1 tarefa por empresa com as obrigações (modelos ETAPA do setor) como etapas; abertas são sincronizadas."""
    mods = fechamento.modelos_etapa(con, m["departamento"])
    criadas = sem = 0
    for e in empresas_l:
        aj = ajs.get((e["cnpj"], m["id"]))
        if aj is not None and aj["modo"] == "NUNCA":
            continue
        itens = fechamento.itens_da_empresa(e, comp, mods, cal, ajs)
        atual = con.execute("SELECT id, status FROM tarefas WHERE empresa = ? AND modelo_id = ? AND competencia = ?",
                            (e["cnpj"], m["id"], comp)).fetchone()
        if atual is not None:
            if atual["status"] in ("PENDENTE", "ANDAMENTO", "DEVOLVIDA"):
                fechamento.sincronizar(con, atual["id"], e, m["id"], comp, itens)
            continue
        if not itens:
            continue
        r = resp.get((e["cnpj"], m["departamento"]))
        tid = con.execute("INSERT INTO tarefas (empresa, modelo_id, departamento, competencia, responsavel_id, criada_em) "
                          "VALUES (?, ?, ?, ?, ?, ?)", (e["cnpj"], m["id"], m["departamento"], comp, r, agora_txt)).lastrowid
        fechamento.sincronizar(con, tid, e, m["id"], comp, itens)
        con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, 'CRIADA', ?)",
                    (tid, agora_txt, quem, f"competência {comp_br(comp)}: {len(itens)} obrigação(ões)"))
        criadas += 1
        sem += r is None
    return criadas, sem


def gerar_automatico(con: sqlite3.Connection, hoje: dt.date, agora: Optional[dt.datetime] = None) -> Optional[Dict]:
    """Uma vez por competência (chamado a cada acesso; barato quando já gerou)."""
    comp = competencia_em_trabalho(con, hoje)
    if (db.ler_parametro(con, "tarefas_geradas_ate") or "") >= comp:
        return None
    if not con.execute("SELECT 1 FROM modelos_obrigacao WHERE ativo = 1").fetchone():
        return None   # sem modelos ainda: tenta de novo quando os coordenadores cadastrarem
    r = gerar(con, comp, "sistema (geração automática)", agora)
    db.gravar_parametro(con, "tarefas_geradas_ate", comp)
    return r


def seguir_carteira(con: sqlite3.Connection, cnpj: str, departamento: str, usuario_id: Optional[int], quem: str,
                    agora: Optional[dt.datetime] = None) -> int:
    """Tarefas abertas da empresa/setor passam para o novo responsável da carteira."""
    agora_txt = db.agora_txt(agora)
    abertas = con.execute(f"SELECT id FROM tarefas WHERE empresa = ? AND departamento = ? AND status IN "
                          f"({','.join('?' * len(ABERTAS))}) AND COALESCE(responsavel_id, 0) <> ?",
                          (cnpj, departamento, *ABERTAS, usuario_id or 0)).fetchall()
    nome = con.execute("SELECT nome FROM usuarios WHERE id = ?", (usuario_id,)).fetchone() if usuario_id else None
    for t in abertas:
        con.execute("UPDATE tarefas SET responsavel_id = ?, atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                    (usuario_id, agora_txt, quem, t["id"]))
        con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                    (t["id"], agora_txt, quem, "RESPONSAVEL", f"carteira: {nome['nome'] if nome else 'sem responsável'}"))
    return len(abertas)


# --------------------------------------------------------------------------------------------- consulta
_SQL = ("SELECT t.*, m.nome obrigacao, m.papel, m.libera_setores, m.aguarda_fiscal, m.revisao_opcional, m.condicional, "
        "m.a_confirmar, m.nota, e.nome empresa_nome, e.apelido, e.ativa empresa_ativa, "
        "e.codigo, e.regime, ur.nome || CASE WHEN ur.excluido_em IS NOT NULL THEN ' (conta excluída)' ELSE '' END "
        "resp_nome, uv.nome || CASE WHEN uv.excluido_em IS NOT NULL THEN ' (conta excluída)' ELSE '' END "
        "revisor_nome FROM tarefas t "
        "JOIN modelos_obrigacao m ON m.id = t.modelo_id JOIN empresas e ON e.cnpj = t.empresa "
        "LEFT JOIN usuarios ur ON ur.id = t.responsavel_id LEFT JOIN usuarios uv ON uv.id = t.revisor_id")


def _pendencias_fiscais(con: sqlite3.Connection) -> Dict[tuple, int]:
    """(empresa, competência) -> nº de tarefas ou etapas do Fiscal que liberam e ainda estão pendentes."""
    saida: Dict[tuple, int] = {}
    for r in con.execute(
            "SELECT t.empresa, t.competencia, SUM(t.status <> 'CONCLUIDA') n FROM tarefas t "
            "JOIN modelos_obrigacao m ON m.id = t.modelo_id WHERE m.libera_setores = 1 AND m.departamento = 'FISCAL' "
            "AND t.arquivada_em IS NULL GROUP BY t.empresa, t.competencia "
            "UNION ALL SELECT t.empresa, t.competencia, SUM(te.situacao = 'PENDENTE' AND t.status <> 'CONCLUIDA') n "
            "FROM tarefa_etapas te JOIN tarefas t ON t.id = te.tarefa_id JOIN modelos_obrigacao m ON m.id = te.modelo_id "
            "WHERE m.libera_setores = 1 AND m.departamento = 'FISCAL' AND t.arquivada_em IS NULL "
            "GROUP BY t.empresa, t.competencia"):
        chave = (r["empresa"], r["competencia"])
        saida[chave] = saida.get(chave, 0) + (r["n"] or 0)
    return saida


def _enriquecer(linhas, hoje: dt.date, pend: Dict[tuple, int]) -> List[Dict]:
    saida = []
    for r in linhas:
        d = dict(r)
        d["atrasada"] = bool(d["prazo"] and d["prazo"] < hoje.isoformat() and d["status"] != "CONCLUIDA")
        d["dias"] = (dt.date.fromisoformat(d["prazo"]) - hoje).days if d["prazo"] else None
        d["fiscal_pendente"] = pend.get((d["empresa"], d["competencia"]), 0) > 0 and d["status"] != "CONCLUIDA"
        d["aguardando_fiscal"] = bool(d["aguarda_fiscal"] and d["fiscal_pendente"])
        d["com_quem"] = (d["revisor_nome"] or "fila de revisão do setor") if d["status"] == "REVISAO" \
            else (d["resp_nome"] or "sem responsável")
        saida.append(d)
    return saida


def _com_etapas(con: sqlite3.Connection, lista: List[Dict]) -> List[Dict]:
    prog = etapas.progresso(con, [t["id"] for t in lista])
    for t in lista:
        p = prog.get(t["id"], {"total": 0, "feitas": 0, "proxima": None, "proxima_aguarda": None})
        t.update(etapas_total=p["total"], etapas_feitas=p["feitas"], etapas_pend=p["total"] - p["feitas"],
                 proxima_etapa=p["proxima"], proxima_aguarda=p["proxima_aguarda"])
        t["exibir_dependencia_fiscal"] = t["aguardando_fiscal"] or (
            t["departamento"] == "CONTABIL" and t["fiscal_pendente"] and p.get("aguarda_etapa_fiscal", False))
    return lista


def listar(con: sqlite3.Connection, hoje: dt.date, departamento: Optional[str] = None, competencia: str = "",
           responsavel: str = "", status: str = "", busca: str = "", situacao: str = "",
           ids: Optional[List[int]] = None, empresa: str = "", historico: bool = False) -> List[Dict]:
    """Tarefas das telas de trabalho: só de empresas ATIVAS e não arquivadas (empresa desativada some na hora,
    sem falso atraso). historico=True (ficha da empresa desativada) traz também as arquivadas e as desativadas."""
    sql, args = _SQL + (" WHERE 1 = 1" if historico else " WHERE t.arquivada_em IS NULL AND e.ativa = 1"), []
    if empresa:
        sql += " AND t.empresa = ?"
        args.append(empresa)
    if departamento:
        sql += " AND t.departamento = ?"
        args.append(departamento)
    if competencia:
        sql += " AND t.competencia = ?"
        args.append(competencia)
    if responsavel == "SEM":
        sql += " AND t.responsavel_id IS NULL"
    elif responsavel:
        sql += " AND t.responsavel_id = ?"
        args.append(int(responsavel))
    if status == "ABERTAS":
        sql += f" AND t.status IN ({','.join('?' * len(ABERTAS))})"
        args += list(ABERTAS)
    elif status in STATUS:
        sql += " AND t.status = ?"
        args.append(status)
    if ids is not None:
        if not ids:
            return []
        sql += f" AND t.id IN ({','.join('?' * len(ids))})"
        args += ids
    lista = _com_etapas(con, _enriquecer(con.execute(sql + " ORDER BY t.prazo IS NULL, t.prazo, e.apelido COLLATE NOCASE",
                                                     args), hoje, _pendencias_fiscais(con)))
    b = busca.strip().lower()
    if b:
        lista = [t for t in lista if b in (t["apelido"] or "").lower() or b in (t["empresa_nome"] or "").lower()
                 or b in t["obrigacao"].lower() or b in t["empresa"]]
    if situacao == "ATRASADAS":
        lista = [t for t in lista if t["atrasada"]]
    elif situacao == "AGUARDANDO_FISCAL":
        lista = [t for t in lista if t["aguardando_fiscal"]]
    elif situacao == "SEMANA":
        lista = [t for t in lista if t["status"] != "CONCLUIDA" and t["dias"] is not None and t["dias"] <= 7]
    return lista


def tarefa(con: sqlite3.Connection, tid: int, hoje: dt.date) -> Optional[Dict]:
    r = con.execute(_SQL + " WHERE t.id = ?", (tid,)).fetchone()
    return _com_etapas(con, _enriquecer([r], hoje, _pendencias_fiscais(con)))[0] if r else None


def eventos(con: sqlite3.Connection, tid: int) -> list:
    return con.execute("SELECT * FROM tarefa_eventos WHERE tarefa_id = ? ORDER BY id DESC", (tid,)).fetchall()


def liberadoras(con: sqlite3.Connection, t: Dict) -> List[str]:
    """Nomes das pendências fiscais de liberação na empresa e competência."""
    chave = (t["empresa"], t["competencia"])
    return [r["nome"] for r in con.execute(
        "SELECT m.nome FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id "
        "WHERE m.libera_setores = 1 AND m.departamento = 'FISCAL' AND t.empresa = ? AND t.competencia = ? "
        "AND t.arquivada_em IS NULL AND t.status <> 'CONCLUIDA' UNION "
        "SELECT te.nome FROM tarefa_etapas te JOIN tarefas t ON t.id = te.tarefa_id "
        "JOIN modelos_obrigacao m ON m.id = te.modelo_id WHERE m.libera_setores = 1 AND m.departamento = 'FISCAL' "
        "AND t.empresa = ? AND t.competencia = ? AND t.arquivada_em IS NULL AND t.status <> 'CONCLUIDA' "
        "AND te.situacao = 'PENDENTE' ORDER BY nome", chave + chave)]


def minhas(con: sqlite3.Connection, usuario, hoje: dt.date) -> Dict[str, List[Dict]]:
    """Caixas da tela inicial do colaborador."""
    minhas_l = listar(con, hoje, responsavel=str(usuario["id"]), status="ABERTAS")
    revisar = []
    deps = list(carteira.SETORES) if usuario["perfil"] == auth.ADMIN else [usuario["departamento"]]
    for dep in deps:
        revisar += [t for t in listar(con, hoje, dep, status="REVISAO")
                    if t["responsavel_id"] != usuario["id"] and t["revisor_id"] in (None, usuario["id"])]
    trabalho = [t for t in minhas_l if t["status"] != "REVISAO"]
    return {
        "devolvidas": [t for t in trabalho if t["status"] == "DEVOLVIDA"],
        "atrasadas": [t for t in trabalho if t["atrasada"] and t["status"] != "DEVOLVIDA"],
        "hoje": [t for t in trabalho if t["dias"] == 0 and t["status"] != "DEVOLVIDA"],
        "semana": [t for t in trabalho if t["dias"] is not None and 0 < t["dias"] <= 7 and t["status"] != "DEVOLVIDA"],
        "depois": [t for t in trabalho if (t["dias"] is None or t["dias"] > 7) and t["status"] != "DEVOLVIDA"],
        "revisar": revisar,
        "em_revisao": [t for t in minhas_l if t["status"] == "REVISAO"],
    }


# --------------------------------------------------------------------------------------------- ações
def _evento(con, tid: int, quem: str, acao: str, detalhe: str = "", agora: Optional[dt.datetime] = None) -> None:
    con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                (tid, db.agora_txt(agora), quem, acao, detalhe))


def acoes_possiveis(t: Dict, usuario, coordena: bool) -> List[str]:
    """Botões que o usuário pode usar nesta tarefa."""
    eh_admin = usuario["perfil"] == auth.ADMIN
    do_setor = eh_admin or usuario["departamento"] == t["departamento"]
    if not do_setor:
        return []
    eh_resp = t["responsavel_id"] == usuario["id"]
    pode_trabalhar = eh_resp or coordena
    a = []
    if t["status"] in ("PENDENTE", "DEVOLVIDA") and pode_trabalhar:
        a.append("INICIAR")
    if t["status"] in ("PENDENTE", "ANDAMENTO", "DEVOLVIDA") and pode_trabalhar and not t.get("etapas_pend"):
        a.append("ENVIAR")
        if t.get("revisao_opcional"):
            a.insert(len(a) - 1, "CONCLUIR")
    if t["status"] == "REVISAO" and not eh_resp:
        if t["revisor_id"] in (None, usuario["id"]):
            a += ["APROVAR", "DEVOLVER"]
        if t["revisor_id"] is None:
            a.insert(0, "ASSUMIR")
    if t.get("condicional") and t["status"] in ABERTAS and t["status"] != "REVISAO" and pode_trabalhar:
        a.append("NAO_APLICA")
    if t["status"] == "CONCLUIDA" and t.get("nao_se_aplica") and pode_trabalhar:
        a.append("VOLTAR_APLICA")
    elif t["status"] == "CONCLUIDA" and coordena:
        a.append("REABRIR")
    a.append("COMENTAR")
    return a


def executar(con: sqlite3.Connection, tid: int, acao: str, usuario, coordena: bool, texto: str = "",
             agora: Optional[dt.datetime] = None, hoje: Optional[dt.date] = None) -> str:
    hoje = hoje or (agora or dt.datetime.now()).date()
    t = tarefa(con, tid, hoje)
    if t is None:
        raise ErroTarefa("Tarefa não encontrada.")
    if acao not in acoes_possiveis(t, usuario, coordena):
        raise ErroTarefa("Esta ação não está disponível para você nesta tarefa.")
    quem, agora_txt = usuario["nome"], db.agora_txt(agora)
    texto = " ".join((texto or "").split())[:1000]

    def mudar(status: str, **extra):
        sets = ", ".join(["status = ?", "atualizado_em = ?", "atualizado_por = ?"] + [f"{k} = ?" for k in extra])
        con.execute(f"UPDATE tarefas SET {sets} WHERE id = ?", (status, agora_txt, quem, *extra.values(), tid))

    if acao == "INICIAR":
        mudar("ANDAMENTO")
        _evento(con, tid, quem, "INICIOU", "aguardando o Fiscal" if t["aguardando_fiscal"] else "", agora)
        return "Tarefa em andamento."
    if acao == "ENVIAR":
        mudar("REVISAO", revisor_id=None)
        _evento(con, tid, quem, "ENVIOU_REVISAO", texto, agora)
        return "Enviada para revisão: qualquer colega do setor pode revisar."
    if acao == "CONCLUIR":
        mudar("CONCLUIDA", revisor_id=None, concluida_em=agora_txt)
        _evento(con, tid, quem, "CONCLUIU", texto, agora)
        return "Tarefa concluída (sem revisão)."
    if acao == "ASSUMIR":
        con.execute("UPDATE tarefas SET revisor_id = ?, atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                    (usuario["id"], agora_txt, quem, tid))
        _evento(con, tid, quem, "ASSUMIU_REVISAO", "", agora)
        return "Revisão assumida."
    if acao == "APROVAR":
        mudar("CONCLUIDA", revisor_id=usuario["id"], concluida_em=agora_txt)
        _evento(con, tid, quem, "APROVOU", texto, agora)
        return "Tarefa aprovada e concluída."
    if acao == "DEVOLVER":
        if len(texto) < 5:
            raise ErroTarefa("Informe o motivo da devolução.")
        mudar("DEVOLVIDA", revisor_id=usuario["id"], devolucoes=t["devolucoes"] + 1)
        _evento(con, tid, quem, "DEVOLVEU", texto, agora)
        return "Tarefa devolvida ao responsável."
    if acao == "REABRIR":
        mudar("ANDAMENTO", concluida_em=None)
        _evento(con, tid, quem, "REABRIU", texto, agora)
        return "Tarefa reaberta."
    if acao == "NAO_APLICA":
        from . import pendencias_fiscal
        if pendencias_fiscal.tem_aberta(con, tid):
            raise ErroTarefa("Há etapa aguardando o Fiscal: espere a liberação ou cancele a pendência.")
        mudar("CONCLUIDA", revisor_id=None, concluida_em=agora_txt, nao_se_aplica=1)
        _evento(con, tid, quem, "NAO_APLICA", texto, agora)
        return "Marcada como não se aplica nesta competência (vale também para as próximas até alguém desfazer)."
    if acao == "VOLTAR_APLICA":
        mudar("PENDENTE", concluida_em=None, nao_se_aplica=0)
        _evento(con, tid, quem, "VOLTOU_APLICA", texto, agora)
        return "A obrigação voltou a valer nesta competência."
    if acao == "COMENTAR":
        if not texto:
            raise ErroTarefa("Escreva o comentário.")
        _evento(con, tid, quem, "COMENTOU", texto, agora)
        return "Comentário registrado."
    raise ErroTarefa("Ação inválida.")


# --------------------------------------------------------------------------------------------- painéis e indicadores
def matriz(lista: List[Dict]) -> Dict:
    """Painel do setor: empresas x obrigações da competência."""
    obrigacoes = sorted({t["obrigacao"] for t in lista}, key=str.lower)
    linhas: Dict[str, Dict] = {}
    for t in lista:
        ln = linhas.setdefault(t["empresa"], {"empresa": t["empresa"], "nome": t["apelido"] or t["empresa_nome"],
                                              "codigo": t["codigo"], "resp": t["resp_nome"], "celulas": {}})
        ln["celulas"][t["obrigacao"]] = t
    return {"obrigacoes": obrigacoes, "linhas": sorted(linhas.values(), key=lambda x: (x["nome"] or "").lower())}


def indicadores(con: sqlite3.Connection, comp: str, hoje: dt.date) -> List[Dict]:
    pend = _pendencias_fiscais(con)
    saida = []
    for dep in carteira.SETORES:
        lista = listar(con, hoje, dep, comp)
        total = len(lista)
        concl = sum(t["status"] == "CONCLUIDA" for t in lista)
        atrasadas = [t for t in lista if t["atrasada"]]
        por_pessoa: Dict[str, int] = {}
        for t in atrasadas:
            por_pessoa[t["com_quem"]] = por_pessoa.get(t["com_quem"], 0) + 1
        saida.append({
            "departamento": dep, "total": total, "concluidas": concl,
            "pct": round(100 * concl / total) if total else 0,
            "revisao": sum(t["status"] == "REVISAO" for t in lista),
            "atrasadas": len(atrasadas), "devolucoes": sum(t["devolucoes"] for t in lista),
            "sem_responsavel": sum(t["responsavel_id"] is None and t["status"] != "CONCLUIDA" for t in lista),
            "aguardando_fiscal": len({t["empresa"] for t in lista if t["aguardando_fiscal"]}),
            "por_pessoa": sorted(por_pessoa.items(), key=lambda x: -x[1])})
    if not any(i["total"] for i in saida) and not pend:
        return []
    return saida


def notificacoes(con: sqlite3.Connection, usuario, agora: dt.datetime) -> List[Dict]:
    """Itens do sino ligados às tarefas (chave estável para marcar como lida)."""
    hoje = agora.date()
    itens = []
    abertas = listar(con, hoje, responsavel=str(usuario["id"]), status="ABERTAS")
    novas: Dict[str, int] = {}
    for t in abertas:
        if t["status"] == "DEVOLVIDA":
            ev = con.execute("SELECT id, usuario, detalhe FROM tarefa_eventos WHERE tarefa_id = ? AND acao = 'DEVOLVEU' "
                             "ORDER BY id DESC LIMIT 1", (t["id"],)).fetchone()
            if ev:
                itens.append({"tipo": "evento", "chave": f"devolvida:{ev['id']}", "url_tarefa": t["id"],
                              "texto": f"{t['obrigacao']} – {t['apelido'] or t['empresa_nome']} devolvida por "
                                       f"{ev['usuario']}: {ev['detalhe']}"})
        elif t["status"] != "REVISAO" and t["dias"] is not None and t["dias"] <= 3:
            quando = "atrasada" if t["dias"] < 0 else ("vence hoje" if t["dias"] == 0 else f"vence em {t['dias']} dia(s)")
            itens.append({"tipo": "atraso", "chave": f"prazo:{t['id']}:{min(t['dias'], 1) if t['dias'] >= 0 else -1}",
                          "url_tarefa": t["id"],
                          "texto": f"{t['obrigacao']} – {t['apelido'] or t['empresa_nome']} {quando} "
                                   f"({comp_br(t['competencia'])})"})
        if t["status"] == "PENDENTE":
            novas[t["competencia"]] = novas.get(t["competencia"], 0) + 1
        if t["aguarda_fiscal"] and not t["aguardando_fiscal"] and t["status"] in ("PENDENTE", "ANDAMENTO"):
            lib = con.execute("SELECT MAX(x) m FROM (SELECT t2.concluida_em x FROM tarefas t2 JOIN modelos_obrigacao m "
                              "ON m.id = t2.modelo_id WHERE m.libera_setores = 1 AND m.departamento = 'FISCAL' AND "
                              "t2.empresa = ? AND t2.competencia = ? AND t2.arquivada_em IS NULL UNION ALL SELECT te.em x "
                              "FROM tarefa_etapas te JOIN tarefas t2 ON t2.id = te.tarefa_id JOIN modelos_obrigacao m ON "
                              "m.id = te.modelo_id WHERE m.libera_setores = 1 AND m.departamento = 'FISCAL' AND "
                              "t2.empresa = ? AND t2.competencia = ? AND te.situacao <> 'PENDENTE')",
                              (t["empresa"], t["competencia"], t["empresa"], t["competencia"])).fetchone()["m"]
            if lib and lib >= db.agora_txt(agora - dt.timedelta(days=7)):
                itens.append({"tipo": "evento", "chave": f"liberada:{t['empresa']}:{t['competencia']}:{lib}",
                              "url_tarefa": t["id"],
                              "texto": f"Fiscal liberou {t['apelido'] or t['empresa_nome']} – "
                                       f"{comp_br(t['competencia'])}: pode seguir com {t['obrigacao']}"})
    for comp, n in novas.items():
        itens.append({"tipo": "evento", "chave": f"novas:{usuario['id']}:{comp}:{n}",
                      "texto": f"{n} tarefa(s) da competência {comp_br(comp)} com você ainda não iniciadas"})
    deps = list(carteira.SETORES) if usuario["perfil"] == auth.ADMIN else [usuario["departamento"]]
    fila = sum(1 for dep in deps for t in listar(con, hoje, dep, status="REVISAO")
               if t["revisor_id"] is None and t["responsavel_id"] != usuario["id"])
    if fila:
        itens.append({"tipo": "evento", "chave": f"fila:{usuario['id']}:{hoje}:{fila}",
                      "texto": f"{fila} tarefa(s) aguardando revisão no seu setor"})
    # comprovantes que expiram em até AVISO_EXPIRA dias (30/11/2026): do responsável da tarefa ou de quem enviou
    limite = db.agora_txt(agora + dt.timedelta(days=AVISO_EXPIRA))
    for r in con.execute(
            "SELECT c.tarefa_id, COUNT(*) n, MIN(c.expira_em) expira, m.nome obrigacao, e.apelido, e.nome empresa_nome "
            "FROM comprovantes c JOIN tarefas t ON t.id = c.tarefa_id JOIN modelos_obrigacao m ON m.id = t.modelo_id "
            "JOIN empresas e ON e.cnpj = t.empresa WHERE e.ativa = 1 AND c.removido_em IS NULL AND c.expirado_em IS NULL "
            "AND c.expira_em <= ? AND (t.responsavel_id = ? OR c.enviado_por = ?) GROUP BY c.tarefa_id",
            (limite, usuario["id"], usuario["nome"])):
        dias = max(0, (dt.datetime.strptime(r["expira"], "%Y-%m-%d %H:%M:%S").date() - hoje).days)
        quando = "hoje" if dias == 0 else ("amanhã" if dias == 1 else f"em {dias} dias")
        itens.append({"tipo": "atraso", "chave": f"comprov:{r['tarefa_id']}:{r['expira'][:10]}", "url_tarefa": r["tarefa_id"],
                      "texto": f"{r['n']} comprovante(s) de {r['obrigacao']} – {r['apelido'] or r['empresa_nome']} "
                               f"expira(m) {quando}: baixe se precisar guardar"})
    return itens
