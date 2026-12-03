"""Empresas desativadas (02/12/2026): inativação lógica de clientes encerrados. Só o Admin desativa/reativa; tarefas
abertas são arquivadas (e voltam ao reativar); a empresa some das telas de trabalho e dos seletores; histórico só para
Admin e coordenadores, somente leitura. Empresas fictícias (sem dados de clientes)."""
import datetime as dt
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import agenda, carteira, db, tarefas  # noqa: E402
from test_sistema_web import admin_logado, consulta, csrf, ctx, entrar  # noqa: E402,F401
from test_tarefas_web import preparar, tarefa_de  # noqa: E402

ALFA = "11111111000111"
BETA = "22222222000122"


def _desativar(c, cnpj, motivo=""):
    tok = csrf(c, "/empresas")
    return c.post(f"/empresas/{cnpj}/desativar", data={"csrf": tok, "motivo": motivo})


def _agenda_empresas(app):
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        return {i["empresa_nome"] for i in agenda.itens(con, "FISCAL", dt.date(2026, 11, 17), 31)}
    finally:
        con.close()


def test_desativar_some_das_telas_e_reativar_devolve(ctx):
    app, _ = ctx   # relógio em 17/11/2026 -> competência 10/2026
    admin = admin_logado(app)
    carlos, _ana, rob, ids = preparar(app, admin)
    admin.get("/")                                          # gera as tarefas de 10/2026
    concluida = tarefa_de(app, ALFA, "Só Simples")
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE tarefas SET status = 'CONCLUIDA' WHERE id = ?", (concluida["id"],))
    con.close()
    abertas_alfa = [t["id"] for t in consulta(app, "SELECT id FROM tarefas WHERE empresa = ? AND status <> 'CONCLUIDA'",
                                              ALFA)]
    assert abertas_alfa and "ALFA COMERCIO" in carlos.get("/tarefas").get_data(as_text=True)
    assert "ALFA COMERCIO" in _agenda_empresas(app)

    # colaborador não desativa
    assert carlos.post(f"/empresas/{ALFA}/desativar", data={"csrf": csrf(carlos, "/tarefas")}).status_code == 403

    r = _desativar(admin, ALFA, "  Encerrou   o contrato ")
    assert r.status_code == 302 and "situacao=DESATIVADAS" in r.headers["Location"]
    assert "arquivada(s)" in admin.get(r.headers["Location"]).get_data(as_text=True)   # consome o aviso
    e = consulta(app, "SELECT * FROM empresas WHERE cnpj = ?", ALFA)[0]
    assert e["ativa"] == 0 and e["desativada_em"] and e["desativada_por"] == "Ana Admin"
    assert e["motivo_desativacao"] == "Encerrou o contrato"
    arq = consulta(app, "SELECT id, arquivada_em, arquivada_motivo FROM tarefas WHERE empresa = ? AND status <> 'CONCLUIDA'",
                   ALFA)
    assert {t["arquivada_motivo"] for t in arq} == {carteira.MOTIVO_ARQUIVO} and all(t["arquivada_em"] for t in arq)
    assert consulta(app, "SELECT arquivada_em FROM tarefas WHERE id = ?", concluida["id"])[0]["arquivada_em"] is None
    assert len(consulta(app, "SELECT * FROM tarefa_eventos WHERE acao = 'ARQUIVADA'")) == len(abertas_alfa)
    hist = consulta(app, "SELECT * FROM empresa_situacao_historico WHERE empresa = ?", ALFA)
    assert [(h["acao"], h["tarefas"]) for h in hist] == [("DESATIVOU", len(abertas_alfa))]
    # carteira mantida, mas não conta na carteira ativa
    assert consulta(app, "SELECT usuario_id FROM carteira WHERE empresa = ? AND departamento = 'FISCAL'",
                    ALFA)[0]["usuario_id"] == ids["carlos"]
    assert any("Desativou ALFA COMERCIO" in a["detalhe"] for a in consulta(app, "SELECT detalhe FROM acessos "
                                                                                "WHERE evento = 'EMPRESA'"))

    # some das telas de trabalho (sem falso atraso) e dos indicadores
    for url in ("/tarefas", "/tarefas/setor/FISCAL", "/tarefas/setor/FISCAL?visao=matriz", "/departamento/FISCAL"):
        assert "ALFA COMERCIO" not in carlos.get(url).get_data(as_text=True), url
    assert "ALFA COMERCIO" not in _agenda_empresas(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        assert all(t["empresa"] != ALFA for t in tarefas.listar(con, dt.date(2026, 11, 17)))
        ind = {i["departamento"]: i for i in tarefas.indicadores(con, "2026-10", dt.date(2026, 11, 17))}
        assert ind["FISCAL"]["total"] == len(tarefas.listar(con, dt.date(2026, 11, 17), "FISCAL", "2026-10"))
        assert not any(n.get("url_tarefa") in abertas_alfa
                       for n in tarefas.notificacoes(con, con.execute("SELECT * FROM usuarios WHERE login = 'carlos'")
                                                     .fetchone(), dt.datetime(2026, 11, 17, 9)))
    finally:
        con.close()
    # seletores: NF de Serviços e Distribuição de Lucros (Contábil)
    nf = rob.get("/contabil/nf").get_data(as_text=True)
    assert f'value="{BETA}"' in nf and f'value="{ALFA}"' not in nf
    calc = rob.get("/contabil/calculos").get_data(as_text=True)
    assert BETA in calc and ALFA not in calc

    # Empresas e Carteira: abas com contador; colaborador não vê as Desativadas nem a ficha
    lista = admin.get("/empresas").get_data(as_text=True)
    assert "ALFA COMERCIO" not in lista and "Desativadas" in lista
    des = admin.get("/empresas?situacao=DESATIVADAS").get_data(as_text=True)
    assert "ALFA COMERCIO" in des and "Encerrou o contrato" in des and "Confirmar reativação" in des
    assert "BETA INDUSTRIA" not in des
    assert "ALFA COMERCIO" in admin.get("/empresas?situacao=DESATIVADAS&busca=alfa").get_data(as_text=True)
    assert "ALFA COMERCIO" not in carlos.get("/empresas?situacao=DESATIVADAS").get_data(as_text=True)
    assert "Desativadas <span" not in carlos.get("/empresas").get_data(as_text=True)
    assert carlos.get(f"/empresas/{ALFA}").status_code == 403
    ficha = admin.get(f"/empresas/{ALFA}").get_data(as_text=True)
    assert "Empresa desativada" in ficha and "Histórico de tarefas" in ficha and "Histórico de situação" in ficha

    # tarefa da desativada: colaborador não abre; Admin só consulta (sem ações e sem POST)
    tid = abertas_alfa[0]
    assert carlos.get(f"/tarefas/{tid}").status_code == 403
    assert admin.get(f"/tarefas/{tid}").status_code == 200
    tok = csrf(admin, f"/tarefas/{tid}")
    assert admin.post(f"/tarefas/{tid}/acao", data={"csrf": tok, "acao": "INICIAR"}).status_code == 403

    # ficha somente leitura; carteira não muda; geração não cria tarefa
    r = admin.post(f"/empresas/{ALFA}", data={"csrf": tok, "regime": "REAL", "setor_FISCAL": "1"})
    assert r.status_code == 302 and consulta(app, "SELECT regime FROM empresas WHERE cnpj = ?", ALFA)[0]["regime"] == "SIMPLES"
    admin.post("/carteira/atribuir", data={"csrf": tok, "departamento": "FISCAL", "usuario_id": "",
                                           "empresas": [ALFA]})
    assert consulta(app, "SELECT COUNT(*) n FROM carteira WHERE empresa = ? AND departamento = 'FISCAL'", ALFA)[0]["n"] == 1
    admin.post("/tarefas/gerar", data={"csrf": tok, "competencia": "2026-11"})
    assert not consulta(app, "SELECT id FROM tarefas WHERE empresa = ? AND competencia = '2026-11'", ALFA)
    assert "já está desativada" in admin.get(_desativar(admin, ALFA).headers["Location"]).get_data(as_text=True)

    # reativar: tarefas arquivadas pela desativação voltam; histórico com as duas ações
    tok = csrf(admin, f"/empresas/{ALFA}")
    r = admin.post(f"/empresas/{ALFA}/reativar", data={"csrf": tok})
    assert r.status_code == 302
    assert consulta(app, "SELECT ativa, desativada_em FROM empresas WHERE cnpj = ?", ALFA)[0] == \
        {"ativa": 1, "desativada_em": None}
    assert not consulta(app, "SELECT id FROM tarefas WHERE empresa = ? AND arquivada_em IS NOT NULL", ALFA)
    assert [h["acao"] for h in consulta(app, "SELECT acao FROM empresa_situacao_historico WHERE empresa = ? "
                                             "ORDER BY id", ALFA)] == ["DESATIVOU", "REATIVOU"]
    assert "ALFA COMERCIO" in carlos.get("/tarefas").get_data(as_text=True)
    with pytest.raises(Exception):   # histórico de situação é somente-inclusão
        con = db.conectar(app.config["CAMINHO_DB"])
        try:
            con.execute("DELETE FROM empresa_situacao_historico")
        finally:
            con.close()


def test_arquivadas_por_outro_motivo_nao_voltam_e_coordenador_consulta(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, _ana, _rob, ids = preparar(app, admin)
    admin.get("/")
    outra = tarefa_de(app, ALFA, "Só Simples")
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE tarefas SET arquivada_em = '2026-11-01 10:00:00' WHERE id = ?", (outra["id"],))  # ex.: fechamento
    con.close()
    _desativar(admin, ALFA)
    tok = csrf(admin, f"/empresas/{ALFA}")
    admin.post(f"/empresas/{ALFA}/reativar", data={"csrf": tok})
    assert consulta(app, "SELECT arquivada_em, arquivada_motivo FROM tarefas WHERE id = ?", outra["id"])[0] == \
        {"arquivada_em": "2026-11-01 10:00:00", "arquivada_motivo": None}
    # coordenador do Fiscal consulta a aba Desativadas e a ficha, mas não desativa/reativa
    _desativar(admin, BETA)
    tok_a = csrf(admin, "/senhas")
    admin.post("/senhas/usuario", data={"csrf": tok_a, "id": ids["carlos"], "nome": "Carlos Lima", "perfil": "COLABORADOR",
                                        "departamento": "FISCAL", "ativo": "1", "coordenador": "1"})
    coord = app.test_client()
    entrar(coord, "SenhaPropria#1", "carlos")
    assert "BETA INDUSTRIA" in coord.get("/empresas?situacao=DESATIVADAS").get_data(as_text=True)
    ficha = coord.get(f"/empresas/{BETA}").get_data(as_text=True)
    assert "Empresa desativada" in ficha and "Confirmar reativação" not in ficha
    assert coord.post(f"/empresas/{BETA}/reativar", data={"csrf": csrf(coord, "/empresas")}).status_code == 403


def test_importacao_nao_reativa(ctx):
    app, _ = ctx
    admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        con.execute("INSERT INTO empresas (cnpj, nome, ativa, codigo) VALUES (?, 'ALFA', 1, 7)", (ALFA,))
        carteira.desativar(con, ALFA, "", "teste")
        rel = [{"documento": ALFA, "codigo": 7, "razao": "ALFA NOVA RAZAO", "apelido": "ALFA", "ie": "", "cnae": "",
                "modulos": "Escrita Fiscal"}]
        orig = carteira.ler_relatorio
        carteira.ler_relatorio = lambda _b: rel
        try:
            s = carteira.importar_relatorios(con, b"x", {})
        finally:
            carteira.ler_relatorio = orig
        e = con.execute("SELECT * FROM empresas WHERE cnpj = ?", (ALFA,)).fetchone()
        assert s["desativadas_no_relatorio"] == 1 and e["ativa"] == 0 and e["nome"] == "ALFA NOVA RAZAO"
        with pytest.raises(carteira.ErroCarteira):
            carteira.reativar(con, BETA, "teste")   # inexistente
    finally:
        con.close()
