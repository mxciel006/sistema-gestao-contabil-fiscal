"""Controle por banco na etapa "Importação de extrato" (03/12/2026). Empresas e contas fictícias."""
import sqlite3
from contextlib import closing

import pytest

from sistema_web import bancos_extrato, db, etapas
from test_etapas_web import ALFA, BETA, RP, SN, etapas_de, instalar_e_gerar, mexer
from test_sistema_web import admin_logado, consulta, csrf, ctx  # noqa: F401
from test_tarefas_web import preparar, tarefa_de


def _plano(app, empresa):
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        con.executemany("INSERT INTO planos_contas (empresa, codigo, classificacao, descricao, analitica) "
                        "VALUES (?, ?, ?, ?, ?)",
                        [(empresa, c, cl, d, a) for c, cl, d, a in (
                            ("4", "1.1.1.01", "CAIXA", 0), ("5", "1.1.1.01.0001", "CAIXA GERAL", 1),
                            ("7", "1.1.1.02", "BANCOS CONTA MOVIMENTO", 0), ("8", "1.1.1.02.0001", "BANCO ALFA", 1),
                            ("9", "1.1.1.02.0002", "BANCO BETA", 1))])
        con.execute("INSERT INTO planos_contas_cargas (empresa, carregado_em, por, arquivo, contas) "
                    "VALUES (?, '2026-12-01 10:00:00', 'teste', 'balancete.xls', 5)", (empresa,))


def test_texto_do_modelo_com_bancos():
    assert etapas.ler_texto("Importação de extrato [Bancos]\nRegera Fiscal [Fiscal]\nXy [Fiscal] [Bancos]") == [
        {"nome": "Importação de extrato", "aguarda": None, "bancos": 1},
        {"nome": "Regera Fiscal", "aguarda": "FISCAL"},
        {"nome": "Xy", "aguarda": "FISCAL", "bancos": 1}]
    assert etapas.ler_texto("Provisiona ICMS [Pede Fiscal]") == [
        {"nome": "Provisiona ICMS", "aguarda": None, "pede_fiscal": 1}]
    with pytest.raises(etapas.ErroEtapa):
        etapas.ler_texto("Etapa [Banco]")


def test_fluxo_por_banco(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, _, rob, _ = preparar(app, admin)
    instalar_e_gerar(app, admin)
    tid = tarefa_de(app, BETA, RP)["id"]
    extrato = etapas_de(app, tid)[0]
    assert extrato["nome"] == "Importação de extrato" and extrato["bancos"] == 1
    tarefa = f"/tarefas/{tid}"

    # sem banco cadastrado: conclui normalmente, com aviso
    tid_alfa = tarefa_de(app, ALFA, SN)["id"]
    alfa = etapas_de(app, tid_alfa)[0]
    assert "Nenhum banco cadastrado" in rob.get(f"/tarefas/{tid_alfa}").get_data(as_text=True)
    mexer(rob, tid_alfa, alfa["id"], "CONCLUIR")
    assert etapas_de(app, tid_alfa)[0]["situacao"] == "CONCLUIDA"

    # sugestões do plano (só as contas dos grupos de bancos) + conta manual
    _plano(app, BETA)
    html = rob.get(tarefa).get_data(as_text=True)
    assert "Sugestões do plano (2)" in html and "CAIXA GERAL" not in html
    base = {"csrf": csrf(rob, tarefa), "tarefa": tid, "etapa_id": extrato["id"]}
    r = rob.post(f"/empresas/{BETA}/bancos", data=dict(base, sugestao=["8", "9"]))
    assert r.headers["Location"].endswith(f"#etapa-{extrato['id']}")
    rob.post(f"/empresas/{BETA}/bancos", data=dict(base, nome="Conta errada", conta_contabil="999"))
    rob.post(f"/empresas/{BETA}/bancos", data=dict(base, nome="Banco Gama CC 1", banco="Gama"))
    rob.post(f"/empresas/{BETA}/bancos", data=dict(base, nome="banco gama cc 1"))          # nome repetido
    bancos = {b["nome"]: b["id"] for b in consulta(app, "SELECT * FROM empresa_bancos WHERE empresa = ?", BETA)}
    assert set(bancos) == {"BANCO ALFA", "BANCO BETA", "Banco Gama CC 1"}
    assert "Sugestões do plano" not in rob.get(tarefa).get_data(as_text=True)

    # trava: com banco pendente a etapa não conclui; Concluir some e mostra quantos faltam
    html = mexer(rob, tid, extrato["id"], "CONCLUIR")
    assert "Faltam 3 banco(s)" in html and "faltam 3 bancos" in html
    assert etapas_de(app, tid)[0]["situacao"] == "PENDENTE"

    def marcar(cliente, banco, acao, obs=""):
        return cliente.post(f"{tarefa}/bancos", data={"csrf": csrf(cliente, "/tarefas"), "etapa_id": extrato["id"],
                                                      "banco_id": bancos[banco], "acao": acao, "obs": obs})

    assert marcar(carlos, "BANCO ALFA", "IMPORTADO").status_code == 403            # Fiscal não mexe
    marcar(rob, "BANCO ALFA", "IMPORTADO")
    marcar(rob, "BANCO BETA", "SEM_MOVIMENTO", "conta parada")
    assert etapas_de(app, tid)[0]["situacao"] == "PENDENTE"
    # encerrar a conta que falta não conclui sozinho; desfazer e remarcar o último conclui
    rob.post(f"/empresas/{BETA}/bancos/{bancos['Banco Gama CC 1']}/situacao",
             data=dict(base, csrf=csrf(rob, tarefa), acao="ENCERRAR", motivo="conta fechada"))
    assert etapas_de(app, tid)[0]["situacao"] == "PENDENTE"
    marcar(rob, "BANCO BETA", "DESFAZER")
    marcar(rob, "BANCO BETA", "SEM_MOVIMENTO")
    assert etapas_de(app, tid)[0]["situacao"] == "CONCLUIDA"
    eventos = [e["detalhe"] for e in consulta(app, "SELECT detalhe FROM tarefa_eventos WHERE tarefa_id = ? AND "
                                                   "acao = 'BANCO_EXTRATO'", tid)]
    assert len(eventos) == 4 and "BANCO BETA: sem movimento – conta parada" in eventos[1]
    assert marcar(rob, "BANCO ALFA", "DESFAZER").status_code == 302                  # etapa encerrada: recusa
    assert consulta(app, "SELECT COUNT(*) n FROM tarefa_etapa_bancos")[0]["n"] == 2

    # somente-inclusão e nada apagado
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        for sql in ("UPDATE empresa_bancos_historico SET detalhe = 'x'", "DELETE FROM empresa_bancos_historico",
                    "DELETE FROM empresa_bancos"):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql)
        acoes = [r["acao"] for r in con.execute("SELECT acao FROM empresa_bancos_historico ORDER BY id")]
    assert acoes == ["INCLUIU", "INCLUIU", "INCLUIU", "ENCERROU"]

    # competência seguinte: conta encerrada fora; ficha mostra e reativa
    instalar_e_gerar(app, admin, "2026-11")
    nov = etapas_de(app, tarefa_de(app, BETA, RP, "2026-11")["id"])[0]
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        lista = bancos_extrato.da_etapa(con, nov, BETA)
    assert nov["bancos"] == 1 and [i["banco"]["nome"] for i in lista["itens"]] == ["BANCO ALFA", "BANCO BETA"]
    ficha = rob.get(f"/empresas/{BETA}").get_data(as_text=True)
    assert 'id="bancos"' in ficha and "Reativar" in ficha and "Encerradas (1)" in ficha
    rob.post(f"/empresas/{BETA}/bancos/{bancos['Banco Gama CC 1']}/situacao",
             data={"csrf": csrf(rob, f"/empresas/{BETA}"), "acao": "REATIVAR"})
    assert consulta(app, "SELECT ativo FROM empresa_bancos WHERE id = ?", bancos["Banco Gama CC 1"])[0]["ativo"] == 1
    # Fiscal não cadastra conta bancária
    assert carlos.post(f"/empresas/{BETA}/bancos", data={"csrf": csrf(carlos, "/tarefas"), "nome": "X banco"}
                       ).status_code == 403
