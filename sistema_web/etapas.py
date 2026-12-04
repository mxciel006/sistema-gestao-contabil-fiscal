"""Esteira por etapas dentro de uma tarefa (25/11/2026, pedido do usuário para o Departamento Contábil).

Regras confirmadas com o usuário:
- O modelo de obrigação pode ter etapas ordenadas. Na geração, as etapas são COPIADAS para cada tarefa: editar o
  modelo depois não muda o que já foi feito. A ordem é só INDICATIVA (dá para adiantar etapas).
- Só o responsável da carteira (ou o Admin) conclui, marca "não se aplica" ou reabre etapas.
- "Não se aplica" vale para a competência; na competência seguinte da mesma empresa a etapa já nasce marcada
  ("como na competência anterior") e pode ser desfeita.
- Dependência de outro setor (Fiscal/DP) só mostra AVISO, nunca bloqueia: a etapa fica "aguardando <setor>"
  enquanto a empresa tiver, na mesma competência, tarefa aberta desse setor marcada como "libera os outros setores".
- Revisão no fim é opcional nos modelos marcados assim (o responsável conclui direto ou envia para revisão).
  Com etapas, concluir ou enviar para revisão exige todas as etapas concluídas ou "não se aplica".
- Empresas RET ou sem regime ficam fora da esteira até o regime ser definido (os modelos só listam REAL/PRESUMIDO
  ou SIMPLES).
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Dict, List, Optional

from . import auth, db

SITUACOES = {"PENDENTE": "Pendente", "CONCLUIDA": "Concluída", "NAO_SE_APLICA": "Não se aplica"}
SETORES_AGUARDA = {"FISCAL": "Fiscal", "DP": "DP"}
ABERTAS_TAREFA = ("PENDENTE", "ANDAMENTO", "DEVOLVIDA")


class ErroEtapa(ValueError):
    pass


# --------------------------------------------------------------------------------------------- modelo
def do_modelo(con: sqlite3.Connection, modelo_id: int) -> list:
    return con.execute("SELECT * FROM modelo_etapas WHERE modelo_id = ? ORDER BY ordem", (modelo_id,)).fetchall()


def texto_do_modelo(con: sqlite3.Connection, modelo_id: int) -> str:
    """Uma etapa por linha; marcas no fim entre colchetes: 'Regera Fiscal [Fiscal]', 'Importação de extrato [Bancos]'."""
    return "\n".join(e["nome"] + (f" [{SETORES_AGUARDA[e['aguarda']]}]" if e["aguarda"] else "")
                     + (" [Bancos]" if e["bancos"] else "") + (" [Pede Fiscal]" if e["pede_fiscal"] else "")
                     + (" [Lucros]" if e["lucros"] else "")
                     for e in do_modelo(con, modelo_id))


def ler_texto(texto: str) -> List[Dict]:
    etapas = []
    for linha in (texto or "").splitlines():
        linha = " ".join(linha.split()).lstrip("-•0123456789.) ").strip()
        if not linha:
            continue
        aguarda, bancos, pede, lucros = None, False, False, False
        while linha.endswith("]") and "[" in linha:
            nome, marca = linha[:linha.rindex("[")].strip(), linha[linha.rindex("[") + 1:-1].strip().upper()
            marca = {"FOLHA": "DP", "DEPARTAMENTO PESSOAL": "DP"}.get(marca, marca)
            if marca == "BANCOS":      # controle por banco (03/12/2026)
                bancos = True
            elif " ".join(marca.split()) in ("PEDE FISCAL", "PEDEFISCAL"):   # botão "Aguardando Fiscal" (04/12/2026)
                pede = True
            elif marca == "LUCROS":    # distribuição de lucros ligada à etapa (04/12/2026)
                lucros = True
            elif marca in SETORES_AGUARDA and aguarda is None:
                aguarda = marca
            else:
                raise ErroEtapa(f"Dependência inválida em '{linha}': use [Fiscal], [DP], [Bancos], [Pede Fiscal] ou [Lucros].")
            linha = nome
        if not 2 <= len(linha) <= 80:
            raise ErroEtapa(f"Etapa com nome inválido: '{linha[:40]}' (2 a 80 caracteres).")
        etapas.append({"nome": linha, "aguarda": aguarda, **({"bancos": 1} if bancos else {}),
                       **({"pede_fiscal": 1} if pede else {}), **({"lucros": 1} if lucros else {})})
    if len(etapas) > 40:
        raise ErroEtapa("No máximo 40 etapas por obrigação.")
    if len({e["nome"].lower() for e in etapas}) != len(etapas):
        raise ErroEtapa("Há etapas repetidas.")
    return etapas


def salvar_do_modelo(con: sqlite3.Connection, modelo_id: int, etapas: List[Dict]) -> None:
    """Troca as etapas do modelo (vale para as tarefas geradas daqui em diante)."""
    con.execute("DELETE FROM modelo_etapas WHERE modelo_id = ?", (modelo_id,))
    for i, e in enumerate(etapas, start=1):
        con.execute("INSERT INTO modelo_etapas (modelo_id, ordem, nome, aguarda, bancos, pede_fiscal, lucros) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)", (modelo_id, i, e["nome"], e.get("aguarda"),
                                                     1 if e.get("bancos") else 0, 1 if e.get("pede_fiscal") else 0,
                                                     1 if e.get("lucros") else 0))


# --------------------------------------------------------------------------------------------- tarefa
def copiar_para_tarefa(con: sqlite3.Connection, tarefa_id: int, modelo_id: int, empresa: str, competencia: str) -> int:
    """Copia as etapas do modelo para a tarefa (idempotente). Herda o 'não se aplica' da competência anterior."""
    if con.execute("SELECT 1 FROM tarefa_etapas WHERE tarefa_id = ? LIMIT 1", (tarefa_id,)).fetchone():
        return 0
    anterior = con.execute(
        "SELECT te.nome FROM tarefa_etapas te JOIN tarefas t ON t.id = te.tarefa_id WHERE t.empresa = ? "
        "AND t.modelo_id = ? AND t.competencia = (SELECT MAX(competencia) FROM tarefas WHERE empresa = ? "
        "AND modelo_id = ? AND competencia < ?) AND te.situacao = 'NAO_SE_APLICA'",
        (empresa, modelo_id, empresa, modelo_id, competencia)).fetchall()
    nao_aplica = {r["nome"].lower() for r in anterior}
    n = 0
    for e in do_modelo(con, modelo_id):
        herda = e["nome"].lower() in nao_aplica
        con.execute("INSERT INTO tarefa_etapas (tarefa_id, ordem, nome, aguarda, situacao, por, obs, bancos, "
                    "pede_fiscal, lucros) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (tarefa_id, e["ordem"], e["nome"], e["aguarda"], "NAO_SE_APLICA" if herda else "PENDENTE",
                     "sistema" if herda else None, "como na competência anterior" if herda else None, e["bancos"],
                     e["pede_fiscal"], e["lucros"]))
        n += 1
    return n


def completar_abertas(con: sqlite3.Connection, modelo_id: int) -> int:
    """Tarefas abertas do modelo que ainda não têm etapas recebem as atuais (ex.: etapas cadastradas depois)."""
    n = 0
    for t in con.execute("SELECT t.id, t.empresa, t.competencia FROM tarefas t WHERE t.modelo_id = ? AND t.status IN "
                         "('PENDENTE', 'ANDAMENTO', 'DEVOLVIDA') AND NOT EXISTS (SELECT 1 FROM tarefa_etapas te "
                         "WHERE te.tarefa_id = t.id) ORDER BY t.competencia", (modelo_id,)).fetchall():
        n += bool(copiar_para_tarefa(con, t["id"], modelo_id, t["empresa"], t["competencia"]))
    return n


def setores_pendentes(con: sqlite3.Connection, empresa: str, competencia: str) -> set:
    """Setores com tarefa 'libera os outros setores' ainda aberta para a empresa na competência."""
    return {r["departamento"] for r in con.execute(
        "SELECT DISTINCT t.departamento FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id "
        "WHERE m.libera_setores = 1 AND t.empresa = ? AND t.competencia = ? AND t.status <> 'CONCLUIDA' "
        "AND t.arquivada_em IS NULL UNION SELECT DISTINCT t.departamento FROM tarefa_etapas te JOIN tarefas t ON "
        "t.id = te.tarefa_id JOIN modelos_obrigacao m ON m.id = te.modelo_id WHERE m.libera_setores = 1 AND "
        "t.empresa = ? AND t.competencia = ? AND te.situacao = 'PENDENTE' AND t.status <> 'CONCLUIDA'",
        (empresa, competencia, empresa, competencia))}


def da_tarefa(con: sqlite3.Connection, t: Dict) -> List[Dict]:
    pend = setores_pendentes(con, t["empresa"], t["competencia"])
    lista = [dict(r) for r in con.execute("SELECT te.*, m.a_confirmar, m.nota, m.retificacao FROM tarefa_etapas te LEFT JOIN "
                                          "modelos_obrigacao m ON m.id = te.modelo_id WHERE te.tarefa_id = ? "
                                          "ORDER BY te.ordem", (t["id"],))]
    proxima = next((e["id"] for e in lista if e["situacao"] == "PENDENTE"), None)
    hoje = dt.date.today()
    for e in lista:
        e["aguardando"] = e["situacao"] == "PENDENTE" and e["aguarda"] in pend
        e["proxima"] = e["id"] == proxima
        e["dias"] = (dt.date.fromisoformat(e["prazo"]) - hoje).days if e.get("prazo") else None
        e["atrasada"] = e["situacao"] == "PENDENTE" and e["dias"] is not None and e["dias"] < 0
    return lista


def progresso(con: sqlite3.Connection, ids: List[int]) -> Dict[int, Dict]:
    """Contagem, próxima etapa e dependência fiscal pendente de cada tarefa."""
    saida: Dict[int, Dict] = {}
    if not ids:
        return saida
    for i in range(0, len(ids), 500):
        parte = ids[i:i + 500]
        for r in con.execute(f"SELECT tarefa_id, ordem, nome, aguarda, situacao FROM tarefa_etapas WHERE tarefa_id IN "
                             f"({','.join('?' * len(parte))}) ORDER BY tarefa_id, ordem", parte):
            p = saida.setdefault(r["tarefa_id"], {"total": 0, "feitas": 0, "proxima": None, "proxima_aguarda": None,
                                                  "aguarda_etapa_fiscal": False})
            p["total"] += 1
            if r["situacao"] != "PENDENTE":
                p["feitas"] += 1
            elif p["proxima"] is None:
                p["proxima"], p["proxima_aguarda"] = r["nome"], r["aguarda"]
            if r["situacao"] == "PENDENTE" and r["aguarda"] == "FISCAL":
                p["aguarda_etapa_fiscal"] = True
    return saida


def pode_mexer(t: Dict, usuario) -> bool:
    """Só o responsável da carteira (ou o Admin), com a tarefa aberta."""
    if t["status"] not in ABERTAS_TAREFA:
        return False
    return usuario["perfil"] == auth.ADMIN or (t["responsavel_id"] is not None and t["responsavel_id"] == usuario["id"])


def pendentes(con: sqlite3.Connection, tarefa_id: int) -> int:
    return con.execute("SELECT COUNT(*) FROM tarefa_etapas WHERE tarefa_id = ? AND situacao = 'PENDENTE'",
                       (tarefa_id,)).fetchone()[0]


def executar(con: sqlite3.Connection, t: Dict, etapa_id: int, acao: str, usuario, obs: str = "",
             agora: Optional[dt.datetime] = None) -> str:
    if not pode_mexer(t, usuario):
        raise ErroEtapa("Só o responsável pela empresa (ou o Admin) movimenta as etapas, com a tarefa aberta.")
    e = con.execute("SELECT * FROM tarefa_etapas WHERE id = ? AND tarefa_id = ?", (etapa_id, t["id"])).fetchone()
    if e is None:
        raise ErroEtapa("Etapa não encontrada.")
    novo = {"CONCLUIR": "CONCLUIDA", "NAO_APLICA": "NAO_SE_APLICA", "DESFAZER": "PENDENTE"}.get(acao)
    if novo is None:
        raise ErroEtapa("Ação inválida.")
    if novo == e["situacao"]:
        raise ErroEtapa("A etapa já está nessa situação.")
    from . import pendencias_fiscal   # pendência "Aguardando Fiscal" aberta bloqueia a etapa (03/12/2026)
    if novo != "PENDENTE" and pendencias_fiscal.tem_aberta(con, t["id"], etapa_id):
        raise ErroEtapa("Esta etapa está aguardando o Fiscal: espere a liberação ou cancele a pendência.")
    if novo == "CONCLUIDA" and e["bancos"]:   # controle por banco (03/12/2026): banco ativo sem marcação trava
        from . import bancos_extrato
        faltam = bancos_extrato.pendentes(con, etapa_id, t["empresa"])
        if faltam:
            raise ErroEtapa(f"Faltam {len(faltam)} banco(s) na conferência dos extratos: {', '.join(faltam)}. "
                            "Marque cada um como Importado ou Sem movimento.")
    if novo == "CONCLUIDA" and e["lucros"]:   # distribuição de lucros (04/12/2026): lote sem importação trava
        from . import lucros
        faltam = lucros.pendencias_importacao(con, t["empresa"], t["competencia"])
        if faltam:
            raise ErroEtapa("Distribuição de lucros ainda não importada no ERP: " + "; ".join(faltam)
                            + ". Marque a importação no lote (ou descarte o lote que não vale).")
    obs = " ".join((obs or "").split())[:300]
    quem, agora_txt = usuario["nome"], db.agora_txt(agora)
    if novo == "PENDENTE":
        con.execute("UPDATE tarefa_etapas SET situacao = 'PENDENTE', por = NULL, em = NULL, obs = NULL WHERE id = ?",
                    (etapa_id,))
    else:
        con.execute("UPDATE tarefa_etapas SET situacao = ?, por = ?, em = ?, obs = ? WHERE id = ?",
                    (novo, quem, agora_txt, obs or None, etapa_id))
    rotulo = {"CONCLUIDA": "ETAPA_CONCLUIDA", "NAO_SE_APLICA": "ETAPA_NAO_APLICA", "PENDENTE": "ETAPA_DESFEITA"}[novo]
    con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                (t["id"], agora_txt, quem, rotulo, f"{e['ordem']}. {e['nome']}" + (f" – {obs}" if obs else "")))
    from . import fechamento
    fechamento.recalcular_prazo(con, t["id"])   # fechamento: o card mostra o próximo prazo pendente
    if t["status"] == "PENDENTE" and novo != "PENDENTE":
        con.execute("UPDATE tarefas SET status = 'ANDAMENTO', atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                    (agora_txt, quem, t["id"]))
        con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                    (t["id"], agora_txt, quem, "INICIOU", "pela primeira etapa"))
    return {"CONCLUIDA": "Etapa concluída.", "NAO_SE_APLICA": "Etapa marcada como não se aplica.",
            "PENDENTE": "Etapa voltou para pendente."}[novo]


def gargalos(con: sqlite3.Connection, departamento: str, competencia: str,
             responsavel_id: Optional[int] = None) -> List[Dict]:
    """Onde as empresas estão paradas: próxima etapa pendente de cada tarefa aberta, por modelo."""
    contagem: Dict[tuple, Dict] = {}
    for r in con.execute(
            "SELECT m.nome modelo, te.ordem, te.nome, te.aguarda FROM tarefas t JOIN modelos_obrigacao m ON m.id = "
            "t.modelo_id JOIN tarefa_etapas te ON te.tarefa_id = t.id WHERE t.departamento = ? AND t.competencia = ? "
            "AND t.status IN ('PENDENTE', 'ANDAMENTO', 'DEVOLVIDA') AND te.situacao = 'PENDENTE' AND te.ordem = ("
            "SELECT MIN(ordem) FROM tarefa_etapas x WHERE x.tarefa_id = t.id AND x.situacao = 'PENDENTE')"
            + (" AND t.responsavel_id = ?" if responsavel_id else ""),
            (departamento, competencia) + ((responsavel_id,) if responsavel_id else ())):
        c = contagem.setdefault((r["modelo"], r["ordem"]), {"modelo": r["modelo"], "ordem": r["ordem"],
                                                             "etapa": r["nome"], "aguarda": r["aguarda"], "qtd": 0})
        c["qtd"] += 1
    return sorted(contagem.values(), key=lambda c: (c["modelo"].lower(), c["ordem"]))


# --------------------------------------------------------------------------------------------- esteira padrão
REAL_PRESUMIDO = ["Importação de extrato [Bancos]", "Reinf / Distribuição de Lucros [Lucros]", "Conferência dos boletos",
                  "Importa NF de serviços [Pede Fiscal]", "Regera Fiscal [Fiscal] [Pede Fiscal]",
                  "Provisiona ICMS [Pede Fiscal]",
                  "Provisiona ICMS ST, Diferencial, Antec. Alíq.", "Regera Folha [DP]", "Lançamento do estoque",
                  "Lança Tarifa Cart. Crédito", "Concilia Folha [DP]",
                  "Provisiona PIS e COFINS [Pede Fiscal]",
                  "Provisiona IRPJ e CSLL", "Verifica Fornecedores com saldo Invertido", "Verifica Impostos"]
SIMPLES = ["Importação de extrato [Bancos]", "Reinf / Distribuição de Lucros [Lucros]", "Conferência dos boletos",
           "Importa NF de serviços [Pede Fiscal]", "Regera Folha [DP]", "Lançamento do estoque", "Lança Tarifa Cart. Crédito",
           "Concilia Folha [DP]", "Regera Fiscal [Fiscal] [Pede Fiscal]",
           "Provisiona Simples Nacional [Pede Fiscal]",
           "Provisiona ICMS ST, Diferencial, Antec. Alíq.", "Verifica Fornecedores com saldo Invertido",
           "Verifica Impostos"]
ANUAIS = ["IBGE", "DEFIS", "VAF", "EBEF", "ECD", "ECF"]


def instalar_esteira_contabil(con: sqlite3.Connection, quem: str, agora: Optional[dt.datetime] = None) -> Dict:
    """Cadastra a esteira do Contábil (idempotente; não altera modelos que já existem com o mesmo nome).
    Mensais: ativos, sem prazo, revisão opcional. Anuais: INATIVOS e sem mês/regime definidos pelo usuário
    (mês provisório 12) até os coordenadores completarem na tela Obrigações."""
    agora_txt = db.agora_txt(agora)
    feitos = {"criados": [], "existentes": []}
    mensais = [("Fechamento mensal – Real/Presumido", "PRESUMIDO,REAL", REAL_PRESUMIDO),
               ("Fechamento mensal – Simples Nacional", "SIMPLES", SIMPLES)]
    for nome, regimes, lista in mensais:
        r = con.execute("SELECT id FROM modelos_obrigacao WHERE departamento = 'CONTABIL' AND nome = ?", (nome,)).fetchone()
        if r:
            feitos["existentes"].append(nome)
            continue
        mid = con.execute("INSERT INTO modelos_obrigacao (departamento, nome, regimes, periodicidade, meses_apos, "
                          "dia_nao_util, libera_setores, aguarda_fiscal, revisao_opcional, ativo, criado_em, criado_por) "
                          "VALUES ('CONTABIL', ?, ?, 'MENSAL', 1, 'MANTER', 0, 0, 1, 1, ?, ?)",
                          (nome, regimes, agora_txt, quem)).lastrowid
        salvar_do_modelo(con, mid, ler_texto("\n".join(lista)))
        feitos["criados"].append(nome)
    for nome in ANUAIS:
        if con.execute("SELECT 1 FROM modelos_obrigacao WHERE departamento = 'CONTABIL' AND nome = ?", (nome,)).fetchone():
            feitos["existentes"].append(nome)
            continue
        con.execute("INSERT INTO modelos_obrigacao (departamento, nome, regimes, periodicidade, mes_anual, meses_apos, "
                    "dia_nao_util, libera_setores, aguarda_fiscal, revisao_opcional, ativo, criado_em, criado_por) "
                    "VALUES ('CONTABIL', ?, 'PRESUMIDO,REAL,SIMPLES', 'ANUAL', 12, 1, 'MANTER', 0, 0, 1, 0, ?, ?)",
                    (nome, agora_txt, quem))
        feitos["criados"].append(nome + " (inativa)")
    return feitos
