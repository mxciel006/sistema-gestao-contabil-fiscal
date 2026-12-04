"""Alerta de retificação do Fiscal (04/12/2026, pedido do usuário).

O Fiscal sinaliza, na etapa do Fechamento Fiscal, que RETIFICOU um arquivo de ICMS ou de PIS/COFINS; um aviso de
altíssima visibilidade aparece para os outros setores, principalmente o Contábil, até alguém do Contábil dar ciência.

Decisões do usuário (04/12/2026):
- Onde: na etapa do Fechamento Fiscal cuja obrigação tem o alerta ligado no modelo (modelos_obrigacao.retificacao =
  ICMS ou PIS_COFINS; ligados: ICMS (MG), ICMS CPR 1200 (SP), EFD ICMS/IPI (MG/SP) -> ICMS; PIS e Cofins,
  EFD-Contribuições -> PIS/COFINS), com a etapa concluída ou não (retificação costuma vir depois da entrega).
- Campos: tributo (vem do modelo, pode trocar), competência retificada (a da tarefa ou até 11 meses antes) e
  descrição OBRIGATÓRIA do que mudou; valor anterior e valor retificado do imposto são opcionais.
- Aviso: banner grande na tarefa do Contábil da empresa (todas as competências abertas), na ficha da empresa, no
  painel do Contábil e em Minhas tarefas; sino + mensagem direta no Chat ao responsável do Contábil (sem responsável:
  Admins e coordenadores do Contábil).
- Encerramento: o Contábil dá CIÊNCIA (responsável da carteira do Contábil, coordenador do Contábil ou Admin;
  comentário opcional). NÃO expira e NÃO trava nenhuma etapa (só avisa).
- Cancelar (sinalizado por engano, motivo obrigatório): quem sinalizou, coordenador do Fiscal ou Admin.
- Uma retificação ABERTA por empresa + competência + tributo. Histórico somente-inclusão (retificacao_fiscal_eventos).
"""
from __future__ import annotations

import datetime as dt
import re
import sqlite3
from typing import Dict, List, Optional

from . import auth, db
from .pendencias_fiscal import _chat, _comp_br, coordena

TRIBUTOS = {"ICMS": "ICMS", "PIS_COFINS": "PIS/COFINS"}
SITUACOES = {"ABERTA": "Aguardando ciência do Contábil", "CIENTE": "Contábil ciente", "CANCELADA": "Cancelada"}
ACOES_EV = {"SINALIZOU": "Sinalizou", "CIENTE": "Deu ciência", "CANCELOU": "Cancelou"}
MIN_DESCRICAO = 10
MESES_ANTES = 11
DIAS_AVISO = 7


class ErroRetificacao(ValueError):
    pass


def _admin(u) -> bool:
    return u["perfil"] == auth.ADMIN


def _texto(txt: str, limite: int = 1000) -> str:
    return " ".join((txt or "").split())[:limite]


def _centavos(valor) -> Optional[int]:
    s = re.sub(r"[R$\s]", "", str(valor or ""))
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        c = round(float(s) * 100)
    except ValueError:
        raise ErroRetificacao(f"Valor inválido: {valor}") from None
    if c < 0 or c > 10 ** 13:
        raise ErroRetificacao(f"Valor fora do limite: {valor}")
    return int(c)


def reais(c: Optional[int]) -> str:
    if c is None:
        return ""
    s = f"{c / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return "R$ " + s


_SQL = ("SELECT r.*, e.nome empresa_nome, e.apelido, e.ativa empresa_ativa, kc.usuario_id contabil_id, "
        "uc.nome contabil_nome, kf.usuario_id fiscal_id FROM retificacoes_fiscal r JOIN empresas e ON e.cnpj = r.empresa "
        "LEFT JOIN carteira kc ON kc.empresa = r.empresa AND kc.departamento = 'CONTABIL' "
        "AND kc.usuario_id IN (SELECT id FROM usuarios WHERE ativo = 1 AND excluido_em IS NULL) "
        "LEFT JOIN usuarios uc ON uc.id = kc.usuario_id "
        "LEFT JOIN carteira kf ON kf.empresa = r.empresa AND kf.departamento = 'FISCAL' "
        "AND kf.usuario_id IN (SELECT id FROM usuarios WHERE ativo = 1 AND excluido_em IS NULL)")


def _dic(r) -> Dict:
    d = dict(r)
    d["empresa_rotulo"] = d["apelido"] or d["empresa_nome"]
    d["tributo_rotulo"] = TRIBUTOS[d["tributo"]]
    d["situacao_rotulo"] = SITUACOES[d["situacao"]]
    d["comp_br"] = _comp_br(d["competencia"])
    d["com_quem"] = d["contabil_nome"] or "Contábil (empresa sem responsável)"
    d["diferenca"] = (d["valor_novo"] - d["valor_anterior"]) if d["valor_novo"] is not None and \
        d["valor_anterior"] is not None else None
    return d


def obter(con: sqlite3.Connection, rid: int) -> Optional[Dict]:
    r = con.execute(_SQL + " WHERE r.id = ?", (rid,)).fetchone()
    return _dic(r) if r else None


def _responsavel(con, empresa: str, dep: str):
    return con.execute("SELECT u.id, u.nome FROM carteira k JOIN usuarios u ON u.id = k.usuario_id WHERE k.empresa = ? "
                       "AND k.departamento = ? AND u.ativo = 1 AND u.excluido_em IS NULL", (empresa, dep)).fetchone()


def _avisados_contabil(con, empresa: str) -> List[int]:
    resp = _responsavel(con, empresa, "CONTABIL")
    if resp:
        return [resp["id"]]
    return [r["id"] for r in con.execute(
        "SELECT id FROM usuarios WHERE ativo = 1 AND excluido_em IS NULL AND (perfil = ? OR "
        "(coordenador = 1 AND departamento = 'CONTABIL'))", (auth.ADMIN,))]


# --------------------------------------------------------------------------------------------- permissões
def pode_sinalizar(con: sqlite3.Connection, t: Dict, u) -> bool:
    if t["departamento"] != "FISCAL" or not t["empresa_ativa"]:
        return False
    if coordena(u, "FISCAL"):
        return True
    if u["departamento"] != "FISCAL":
        return False
    resp = _responsavel(con, t["empresa"], "FISCAL")
    return u["id"] in (t["responsavel_id"], resp["id"] if resp else None)


def pode_ciencia(r: Dict, u) -> bool:
    if r["situacao"] != "ABERTA" or not r["empresa_ativa"]:
        return False
    return coordena(u, "CONTABIL") or (u["departamento"] == "CONTABIL" and r["contabil_id"] == u["id"])


def pode_cancelar(r: Dict, u) -> bool:
    if r["situacao"] != "ABERTA" or not r["empresa_ativa"]:
        return False
    return coordena(u, "FISCAL") or r["sinalizada_por_id"] == u["id"]


def pode_ver(r: Dict, u) -> bool:
    if _admin(u) or coordena(u, "FISCAL") or coordena(u, "CONTABIL"):
        return True
    if u["departamento"] == "CONTABIL":
        return r["contabil_id"] == u["id"]
    if u["departamento"] == "FISCAL":
        return u["id"] in (r["fiscal_id"], r["sinalizada_por_id"])
    return False


def competencias(comp: str) -> List[str]:
    """A competência da tarefa e as 11 anteriores (mais recente primeiro)."""
    a, m = int(comp[:4]), int(comp[5:7])
    saida = []
    for _ in range(MESES_ANTES + 1):
        saida.append(f"{a:04d}-{m:02d}")
        a, m = (a - 1, 12) if m == 1 else (a, m - 1)
    return saida


# --------------------------------------------------------------------------------------------- ações
def _evento(con, rid: int, u, acao: str, texto: str, agora_txt: str) -> None:
    con.execute("INSERT INTO retificacao_fiscal_eventos (retificacao_id, data_hora, usuario_id, usuario, acao, texto) "
                "VALUES (?, ?, ?, ?, ?, ?)", (rid, agora_txt, u["id"], u["nome"], acao, texto or None))


def _evento_tarefa(con, tid: int, u, acao: str, detalhe: str, agora_txt: str) -> None:
    con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                (tid, agora_txt, u["nome"], acao, detalhe))


def sinalizar(con: sqlite3.Connection, t: Dict, etapa_id: int, campos: Dict, u,
              agora: Optional[dt.datetime] = None) -> Dict:
    """Grava a retificação (a transação é de quem chama) e avisa o Contábil pelo Chat."""
    if t["departamento"] != "FISCAL":
        raise ErroRetificacao("A retificação é sinalizada nas etapas do Fechamento Fiscal.")
    if not t["empresa_ativa"]:
        raise ErroRetificacao("Empresa desativada: a tarefa é somente leitura.")
    if not pode_sinalizar(con, t, u):
        raise ErroRetificacao("Só o responsável pela empresa no Fiscal (ou o coordenador/Admin) sinaliza retificação.")
    e = con.execute("SELECT te.*, m.retificacao FROM tarefa_etapas te LEFT JOIN modelos_obrigacao m ON m.id = "
                    "te.modelo_id WHERE te.id = ? AND te.tarefa_id = ?", (etapa_id, t["id"])).fetchone()
    if e is None:
        raise ErroRetificacao("Etapa não encontrada.")
    if not e["retificacao"]:
        raise ErroRetificacao("Esta obrigação não tem o alerta de retificação (Obrigações > editar).")
    tributo = (campos.get("tributo") or e["retificacao"]).upper()
    if tributo not in TRIBUTOS:
        raise ErroRetificacao("Escolha o tributo: ICMS ou PIS/COFINS.")
    comp = campos.get("competencia") or t["competencia"]
    if comp not in competencias(t["competencia"]):
        raise ErroRetificacao("Competência inválida: use a da tarefa ou uma das 11 anteriores.")
    descricao = _texto(campos.get("descricao", ""))
    if len(descricao) < MIN_DESCRICAO:
        raise ErroRetificacao(f"Descreva o que foi retificado (mínimo {MIN_DESCRICAO} caracteres).")
    v_ant, v_novo = _centavos(campos.get("valor_anterior")), _centavos(campos.get("valor_novo"))
    if con.execute("SELECT 1 FROM retificacoes_fiscal WHERE empresa = ? AND competencia = ? AND tributo = ? "
                   "AND situacao = 'ABERTA'", (t["empresa"], comp, tributo)).fetchone():
        raise ErroRetificacao(f"Já há uma retificação de {TRIBUTOS[tributo]} de {_comp_br(comp)} aguardando ciência "
                              "do Contábil.")
    agora_txt = db.agora_txt(agora)
    rid = con.execute(
        "INSERT INTO retificacoes_fiscal (empresa, competencia, tributo, descricao, valor_anterior, valor_novo, "
        "tarefa_id, etapa_id, etapa_nome, sinalizada_por_id, sinalizada_por, sinalizada_em) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (t["empresa"], comp, tributo, descricao, v_ant, v_novo, t["id"], etapa_id, e["nome"], u["id"], u["nome"],
         agora_txt)).lastrowid
    r = obter(con, rid)
    valores = _valores_txt(r)
    _evento(con, rid, u, "SINALIZOU", f"{TRIBUTOS[tributo]} {_comp_br(comp)}: {descricao}{valores}", agora_txt)
    _evento_tarefa(con, t["id"], u, "RETIFICACAO", f"{e['nome']} – {TRIBUTOS[tributo]} {_comp_br(comp)}: {descricao}",
                   agora_txt)
    sem = not r["contabil_id"]
    _chat(con, u, _avisados_contabil(con, t["empresa"]),
          f"⚠ RETIFICAÇÃO DE {TRIBUTOS[tributo].upper()} – Fiscal\nEmpresa: {r['empresa_rotulo']}\n"
          f"Competência retificada: {_comp_br(comp)}\nObrigação: {e['nome']}\nO que mudou: {descricao}{valores}\n"
          f"Sinalizado por: {u['nome']}\nConfira a contabilidade e dê ciência na tarefa do Contábil ou na ficha da "
          "empresa." + ("\n(A empresa está sem responsável na carteira do Contábil.)" if sem else ""), agora_txt)
    return r


def _valores_txt(r: Dict) -> str:
    if r["valor_anterior"] is None and r["valor_novo"] is None:
        return ""
    partes = []
    if r["valor_anterior"] is not None:
        partes.append(f"antes {reais(r['valor_anterior'])}")
    if r["valor_novo"] is not None:
        partes.append(f"retificado {reais(r['valor_novo'])}")
    return " (" + ", ".join(partes) + ")"


def dar_ciencia(con: sqlite3.Connection, rid: int, comentario: str, u, agora: Optional[dt.datetime] = None) -> Dict:
    r = obter(con, rid)
    if r is None:
        raise ErroRetificacao("Retificação não encontrada.")
    if r["situacao"] != "ABERTA":
        raise ErroRetificacao("Esta retificação já foi encerrada.")
    if not pode_ciencia(r, u):
        raise ErroRetificacao("Só o responsável pela empresa no Contábil (ou o coordenador/Admin) dá ciência.")
    return _encerrar(con, r, "CIENTE", _texto(comentario), u, agora)


def cancelar(con: sqlite3.Connection, rid: int, motivo: str, u, agora: Optional[dt.datetime] = None) -> Dict:
    r = obter(con, rid)
    if r is None:
        raise ErroRetificacao("Retificação não encontrada.")
    if r["situacao"] != "ABERTA":
        raise ErroRetificacao("Esta retificação já foi encerrada.")
    if not pode_cancelar(r, u):
        raise ErroRetificacao("Só quem sinalizou, o coordenador do Fiscal ou o Admin cancela a retificação.")
    motivo = _texto(motivo)
    if len(motivo) < 5:
        raise ErroRetificacao("Informe o motivo do cancelamento.")
    return _encerrar(con, r, "CANCELADA", motivo, u, agora)


def _encerrar(con, r: Dict, novo: str, texto: str, u, agora) -> Dict:
    agora_txt = db.agora_txt(agora)
    con.execute("UPDATE retificacoes_fiscal SET situacao = ?, encerrada_em = ?, encerrada_por_id = ?, encerrada_por = ?, "
                "comentario = ? WHERE id = ? AND situacao = 'ABERTA'",
                (novo, agora_txt, u["id"], u["nome"], texto or None, r["id"]))
    acao = "CIENTE" if novo == "CIENTE" else "CANCELOU"
    _evento(con, r["id"], u, acao, texto, agora_txt)
    _evento_tarefa(con, r["tarefa_id"], u, "RETIFICACAO_" + acao,
                   f"{r['tributo_rotulo']} {r['comp_br']}" + (f" – {texto}" if texto else ""), agora_txt)
    cab = f"Empresa: {r['empresa_rotulo']}\nRetificação de {r['tributo_rotulo']} – {r['comp_br']}\n" \
          f"O que mudou: {r['descricao']}\n"
    if novo == "CIENTE":
        _chat(con, u, [r["sinalizada_por_id"]], f"✔ Contábil ciente – {u['nome']}\n{cab}"
              + (f"Comentário: {texto}" if texto else ""), agora_txt)
    else:
        _chat(con, u, _avisados_contabil(con, r["empresa"]) + [r["sinalizada_por_id"]],
              f"✖ Retificação cancelada por {u['nome']}\n{cab}Motivo: {texto}", agora_txt)
    return obter(con, r["id"])


# --------------------------------------------------------------------------------------------- consultas
def da_empresa(con: sqlite3.Connection, empresa: str, so_abertas: bool = True) -> List[Dict]:
    sql = _SQL + " WHERE r.empresa = ?" + (" AND r.situacao = 'ABERTA'" if so_abertas else "")
    return [_dic(r) for r in con.execute(sql + " ORDER BY r.situacao <> 'ABERTA', r.id DESC", (empresa,))]


def abertas_visiveis(con: sqlite3.Connection, u) -> List[Dict]:
    """Para o painel do setor e Minhas tarefas: abertas que o usuário pode ver (empresas ativas)."""
    return [r for r in (_dic(x) for x in con.execute(_SQL + " WHERE r.situacao = 'ABERTA' AND e.ativa = 1 "
                                                            "ORDER BY r.id DESC")) if pode_ver(r, u)]


def ultima_por_etapa(con: sqlite3.Connection, tarefa_id: int) -> Dict[int, Dict]:
    saida: Dict[int, Dict] = {}
    for r in con.execute(_SQL + " WHERE r.tarefa_id = ? ORDER BY r.id", (tarefa_id,)):
        saida[r["etapa_id"]] = _dic(r)
    return saida


def eventos(con: sqlite3.Connection, rid: int) -> list:
    return con.execute("SELECT * FROM retificacao_fiscal_eventos WHERE retificacao_id = ? ORDER BY id", (rid,)).fetchall()


def notificacoes(con: sqlite3.Connection, u, agora: dt.datetime) -> List[Dict]:
    itens: List[Dict] = []
    avisa_sem = _admin(u) or (bool(u["coordenador"]) and u["departamento"] == "CONTABIL")
    for x in con.execute(_SQL + " WHERE r.situacao = 'ABERTA' AND e.ativa = 1 AND r.sinalizada_por_id IS NOT ? "
                                "AND (kc.usuario_id = ? OR (kc.usuario_id IS NULL AND ?)) ORDER BY r.id",
                         (u["id"], u["id"], 1 if avisa_sem else 0)):
        r = _dic(x)
        itens.append({"tipo": "evento", "chave": f"retif:{r['id']}", "url": f"/empresas/{r['empresa']}#retificacoes",
                      "texto": f"⚠ Retificação de {r['tributo_rotulo']} ({r['comp_br']}) · Empresa: "
                               f"{r['empresa_rotulo']} · {r['descricao']} · Fiscal: {r['sinalizada_por']} · "
                               "dê ciência"})
    desde = db.agora_txt(agora - dt.timedelta(days=DIAS_AVISO))
    for x in con.execute(_SQL + " WHERE r.situacao = 'CIENTE' AND r.encerrada_em >= ? AND e.ativa = 1 "
                                "AND r.sinalizada_por_id = ? AND r.encerrada_por_id IS NOT ?", (desde, u["id"], u["id"])):
        r = _dic(x)
        itens.append({"tipo": "evento", "chave": f"retif-ciente:{r['id']}", "url_tarefa": r["tarefa_id"],
                      "texto": f"Contábil ciente ({r['encerrada_por']}): retificação de {r['tributo_rotulo']} "
                               f"{r['comp_br']} – {r['empresa_rotulo']}"
                               + (f" · {r['comentario']}" if r["comentario"] else "")})
    return itens
