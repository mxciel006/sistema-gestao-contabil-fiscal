"""Agenda de vencimentos e conclusão em lote (30/11/2026). Dados fictícios."""
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import agenda, db, fiscal_carga  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401
from test_perfil_fiscal import _etapas, _fechamento_de, _preparar  # noqa: E402


def _montar(app):
    _preparar(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE modelos_obrigacao SET ativo = 1 WHERE departamento = 'FISCAL'")
    fiscal_carga.converter_fechamento(con, "teste", dt.date(2026, 12, 5))
    con.close()


def test_agrupa_por_dia_com_atrasadas_no_topo(ctx):
    app, _ = ctx
    admin_logado(app)
    _montar(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    hoje = dt.date(2026, 12, 9)
    lista = agenda.itens(con, "FISCAL", hoje, 7)
    con.close()
    assert lista and all(x["prazo"] <= "2026-12-15" for x in lista)
    grupos = agenda.agrupar(lista, hoje)
    assert grupos[0]["rotulo"] == "Atrasadas" and all(x["atrasada"] for x in grupos[0]["itens"])
    assert [g["chave"] for g in grupos[1:]] == sorted(g["chave"] for g in grupos[1:])
    r = agenda.resumo(lista, hoje)
    assert r["total"] == len(lista) and r["atrasadas"] == len(grupos[0]["itens"])


def test_tela_lote_e_visibilidade(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    _montar(app)
    html = admin.get("/agenda?setor=FISCAL&periodo=31").get_data(as_text=True)
    assert "Agenda de vencimentos" in html and "Concluir marcadas" in html and "Por responsável" in html
    con = db.conectar(app.config["CAMINHO_DB"])
    alfa = _fechamento_de(con, "11111111000111")
    beta = _fechamento_de(con, "22222222000122")
    ea, eb = _etapas(con, alfa["id"])[0], _etapas(con, beta["id"])[0]
    con.close()
    tok = csrf(admin, "/agenda")
    r = admin.post("/agenda/concluir", data={"csrf": tok, "setor": "FISCAL", "quem": "todas", "periodo": "31",
                                             "etapas": [str(ea["id"]), str(eb["id"])]})
    assert r.status_code == 302 and "periodo=31" in r.headers["Location"]
    assert {x["situacao"] for x in consulta(app, "SELECT situacao FROM tarefa_etapas WHERE id IN (?, ?)",
                                            ea["id"], eb["id"])} == {"CONCLUIDA"}
    assert consulta(app, "SELECT status FROM tarefas WHERE id = ?", alfa["id"])[0]["status"] == "ANDAMENTO"
    assert any("pela agenda" in x["detalhe"] for x in consulta(app, "SELECT detalhe FROM acessos WHERE evento = 'TAREFA'"))
    # colaborador: só vê e conclui as próprias; etapa de outro é pulada
    rui = colaborador_logado(app, admin, "Rui Fiscal", "ruif", "FISCAL")
    uid = consulta(app, "SELECT id FROM usuarios WHERE login = 'ruif'")[0]["id"]
    tok = csrf(admin, "/empresas")
    admin.post("/carteira/atribuir", data={"csrf": tok, "departamento": "FISCAL", "usuario_id": uid,
                                           "empresas": ["11111111000111"]})
    html = rui.get("/agenda?periodo=31").get_data(as_text=True)
    assert "ALFA" in html and "BETA" not in html and "Por responsável" not in html
    con = db.conectar(app.config["CAMINHO_DB"])
    pend_a = [e for e in _etapas(con, alfa["id"]) if e["situacao"] == "PENDENTE"][0]
    pend_b = [e for e in _etapas(con, beta["id"]) if e["situacao"] == "PENDENTE"][0]
    con.close()
    tok = csrf(rui, "/agenda")
    r = rui.post("/agenda/concluir", data={"csrf": tok, "setor": "FISCAL", "periodo": "31",
                                           "etapas": [str(pend_a["id"]), str(pend_b["id"])]})
    msg = rui.get(r.headers["Location"]).get_data(as_text=True)
    assert "1 etapa(s) concluída(s)" in msg and "1 não puderam" in msg
    assert consulta(app, "SELECT situacao FROM tarefa_etapas WHERE id = ?", pend_b["id"])[0]["situacao"] == "PENDENTE"
    # outro setor não abre a agenda do Fiscal
    rob = colaborador_logado(app, admin, "Roberto Dias", "roberto", "CONTABIL", nova="SenhaDoRob#1")
    assert rob.get("/agenda?setor=FISCAL").status_code == 403
