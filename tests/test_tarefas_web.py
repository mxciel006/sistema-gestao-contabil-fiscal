"""v2.1 etapa 2 - tarefas por empresa e competência: geração, prazo em dia útil, revisão/devolução, liberação pelo
Fiscal, carteira, permissões, sino e indicadores. Empresas fictícias (sem dados de clientes)."""
import datetime as dt
import pathlib
import re
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import db, tarefas  # noqa: E402
from test_sistema_web import (acessos, admin_logado, colaborador_logado, consulta, csrf, ctx,  # noqa: E402,F401
                              entrar)

EMPRESAS = [  # cnpj fictício, nome, regime, fiscal, contábil, dp
    ("11111111000111", "ALFA COMERCIO", "SIMPLES", 1, 1, 1),
    ("22222222000122", "BETA INDUSTRIA", "REAL", 1, 1, 1),
    ("33333333000133", "GAMA SERVICOS", "PRESUMIDO", 0, 1, 1),   # sem Fiscal
    ("44444444000144", "DELTA SEM REGIME", None, 1, 1, 0),
]


def preparar(app, admin):
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE empresas SET ativa = 0")   # empresa de exemplo do ambiente de teste não entra
    for cnpj, nome, reg, f, c, d in EMPRESAS:
        con.execute("INSERT INTO empresas (cnpj, nome, ativa, apelido, regime, setor_fiscal, setor_contabil, setor_dp) "
                    "VALUES (?, ?, 1, ?, ?, ?, ?, ?)", (cnpj, nome, nome, reg, f, c, d))
    con.close()
    carlos = colaborador_logado(app, admin, "Carlos Lima", "carlos", "FISCAL")
    ana = colaborador_logado(app, admin, "Ana Souza", "ana", "FISCAL", nova="SenhaDaAna#1")
    rob = colaborador_logado(app, admin, "Roberto Dias", "roberto", "CONTABIL", nova="SenhaDoRob#1")
    ids = {r["login"]: r["id"] for r in consulta(app, "SELECT id, login FROM usuarios")}
    tok = csrf(admin, "/empresas")
    admin.post("/carteira/atribuir", data={"csrf": tok, "departamento": "FISCAL", "usuario_id": ids["carlos"],
                                           "empresas": [e[0] for e in EMPRESAS]})
    admin.post("/carteira/atribuir", data={"csrf": tok, "departamento": "CONTABIL", "usuario_id": ids["roberto"],
                                           "empresas": [e[0] for e in EMPRESAS[:2]]})
    tok = csrf(admin, "/obrigacoes")
    modelos = [
        {"departamento": "FISCAL", "nome": "Lançamento de NF", "periodicidade": "MENSAL", "dia_prazo": "10",
         "meses_apos": "1", "dia_nao_util": "ANTECIPAR", "libera_setores": "1"},
        {"departamento": "FISCAL", "nome": "Só Simples", "periodicidade": "MENSAL", "regimes": ["SIMPLES"],
         "dia_prazo": "20", "meses_apos": "1", "dia_nao_util": "POSTERGAR"},
        {"departamento": "CONTABIL", "nome": "Conciliação", "periodicidade": "MENSAL", "dia_prazo": "25",
         "meses_apos": "1", "aguarda_fiscal": "1"},
        {"departamento": "CONTABIL", "nome": "Trimestral", "periodicidade": "TRIMESTRAL", "dia_prazo": "30"},
        {"departamento": "DP", "nome": "Anual de outubro", "periodicidade": "ANUAL", "mes_anual": "10"},
    ]
    for m in modelos:
        assert admin.post("/obrigacoes/salvar", data=dict(m, csrf=tok)).status_code == 302
    return carlos, ana, rob, ids


def tarefa_de(app, empresa, obrigacao, comp="2026-10"):
    return consulta(app, "SELECT t.* FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id WHERE t.empresa = ? "
                         "AND m.nome = ? AND t.competencia = ?", empresa, obrigacao, comp)[0]


def acao(c, tid, acao_, texto=""):
    tok = csrf(c, f"/tarefas/{tid}")
    r = c.post(f"/tarefas/{tid}/acao", data={"csrf": tok, "acao": acao_, "texto": texto})
    return c.get(r.headers["Location"]).get_data(as_text=True) if r.status_code == 302 else r


def test_prazo_dia_util_e_periodicidade():
    m = {"dia_prazo": 10, "meses_apos": 1, "dia_nao_util": "ANTECIPAR", "periodicidade": "MENSAL", "mes_anual": None}
    assert tarefas.calcular_prazo(m, "2026-10", set()) == "2026-11-10"          # terça
    assert tarefas.calcular_prazo(dict(m, dia_prazo=15), "2026-10", set()) == "2026-11-13"   # dom 15 -> sex 13
    assert tarefas.calcular_prazo(dict(m, dia_prazo=15, dia_nao_util="POSTERGAR"), "2026-10", set()) == "2026-11-16"
    assert tarefas.calcular_prazo(dict(m, dia_prazo=15, dia_nao_util="MANTER"), "2026-10", set()) == "2026-11-15"
    assert tarefas.calcular_prazo(m, "2026-10", {"2026-11-10"}) == "2026-11-09"  # feriado cadastrado
    assert tarefas.calcular_prazo(dict(m, dia_prazo=31), "2026-01", set()) == "2026-02-27"   # 28/02 é sábado
    assert tarefas.calcular_prazo(dict(m, meses_apos=3), "2026-11", set()) == "2027-02-10"
    assert tarefas.calcular_prazo(dict(m, dia_prazo=None), "2026-10", set()) is None
    assert tarefas.competencia_padrao(dt.date(2026, 1, 5)) == "2025-12"
    assert [tarefas.aplica_na_competencia({"periodicidade": "TRIMESTRAL", "mes_anual": None}, f"2026-{m:02d}")
            for m in (3, 4, 12)] == [True, False, True]


def test_geracao_automatica_regime_setor_e_idempotente(ctx):
    app, _ = ctx   # relógio em 17/11/2026 -> competência 10/2026
    admin = admin_logado(app)
    preparar(app, admin)
    admin.get("/")                       # cada obrigação cadastrada já completou as tarefas da competência 10/2026
    linhas = consulta(app, "SELECT m.nome, t.empresa, t.prazo, t.responsavel_id FROM tarefas t "
                           "JOIN modelos_obrigacao m ON m.id = t.modelo_id ORDER BY m.nome, t.empresa")
    por = {}
    for l in linhas:
        por.setdefault(l["nome"], []).append(l["empresa"])
    assert por["Lançamento de NF"] == ["11111111000111", "22222222000122", "44444444000144"]   # GAMA não tem Fiscal
    assert por["Só Simples"] == ["11111111000111"]                                              # filtro de regime
    assert len(por["Conciliação"]) == 4 and "Trimestral" not in por                            # outubro não é trimestre
    assert por["Anual de outubro"] == ["11111111000111", "22222222000122", "33333333000133"]  # DELTA sem DP
    assert {l["prazo"] for l in linhas if l["nome"] == "Só Simples"} == {"2026-11-20"}
    assert db.ler_parametro(db.conectar(app.config["CAMINHO_DB"]), "tarefas_geradas_ate") == "2026-10"
    n = len(linhas)
    admin.get("/")
    tok = csrf(admin, "/configuracoes")
    r = admin.post("/tarefas/gerar", data={"csrf": tok, "competencia": "2026-10"})
    assert "0 tarefa(s) criada(s)" in admin.get(r.headers["Location"]).get_data(as_text=True)
    assert len(consulta(app, "SELECT * FROM tarefas")) == n
    r = admin.post("/tarefas/gerar", data={"csrf": tok, "competencia": "2026-12"})
    assert "Trimestral" in [l["nome"] for l in consulta(app, "SELECT m.nome FROM tarefas t JOIN modelos_obrigacao m "
                                                             "ON m.id = t.modelo_id WHERE t.competencia = '2026-12'")]
    gama = tarefa_de(app, "33333333000133", "Conciliação")
    assert gama["responsavel_id"] is None                                     # sem carteira no Contábil
    assert any("Gerou" in a["detalhe"] for a in acessos(app) if a["evento"] == "TAREFA")


def test_fluxo_revisao_devolucao_e_historico(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    admin.get("/")
    t = tarefa_de(app, "11111111000111", "Lançamento de NF")
    assert "Lançamento de NF" in carlos.get("/tarefas").get_data(as_text=True)          # caixa do responsável
    assert ana.get(f"/tarefas/{t['id']}").status_code == 403                            # não é a responsável
    acao(carlos, t["id"], "INICIAR")
    acao(carlos, t["id"], "ENVIAR")
    assert "Esta ação não está disponível" in acao(carlos, t["id"], "APROVAR")           # não revisa a própria
    assert "Lançamento de NF" in ana.get("/tarefas").get_data(as_text=True).split('id="revisar"')[1]
    assert "Informe o motivo" in acao(ana, t["id"], "DEVOLVER", "ok")
    acao(ana, t["id"], "DEVOLVER", "Faltou a nota 123 de entrada")
    linha = consulta(app, "SELECT * FROM tarefas WHERE id = ?", t["id"])[0]
    assert (linha["status"], linha["devolucoes"], linha["revisor_id"]) == ("DEVOLVIDA", 1, ids["ana"])
    html = carlos.get("/tarefas").get_data(as_text=True)
    assert "Devolvidas para você" in html and "devolvida por Ana Souza: Faltou a nota 123" in html   # sino
    acao(carlos, t["id"], "ENVIAR", "Corrigido")
    acao(ana, t["id"], "ASSUMIR")
    acao(ana, t["id"], "APROVAR")
    linha = consulta(app, "SELECT * FROM tarefas WHERE id = ?", t["id"])[0]
    assert linha["status"] == "CONCLUIDA" and linha["concluida_em"]
    acoes = [e["acao"] for e in consulta(app, "SELECT acao FROM tarefa_eventos WHERE tarefa_id = ? ORDER BY id", t["id"])]
    assert acoes == ["CRIADA", "INICIOU", "ENVIOU_REVISAO", "DEVOLVEU", "ENVIOU_REVISAO", "ASSUMIU_REVISAO", "APROVOU"]
    with pytest.raises(Exception):
        consulta(app, "DELETE FROM tarefa_eventos")
    acao(carlos, t["id"], "COMENTAR", "Arquivo no Z:")
    assert "Arquivo no Z:" in carlos.get(f"/tarefas/{t['id']}").get_data(as_text=True)
    assert "Reabrir" not in carlos.get(f"/tarefas/{t['id']}").get_data(as_text=True)    # só coordenador/Admin
    acao(admin, t["id"], "REABRIR", "conferir de novo")
    assert consulta(app, "SELECT status FROM tarefas WHERE id = ?", t["id"])[0]["status"] == "ANDAMENTO"
    det = [a["detalhe"] for a in acessos(app) if a["evento"] == "TAREFA"]
    assert any(d.startswith("Devolveu Lançamento de NF – ALFA COMERCIO (10/2026): Faltou a nota") for d in det)


def test_liberacao_pelo_fiscal_e_permissoes(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    admin.get("/")
    conc = tarefa_de(app, "11111111000111", "Conciliação")
    nf = tarefa_de(app, "11111111000111", "Lançamento de NF")
    html = rob.get(f"/tarefas/{conc['id']}").get_data(as_text=True)
    assert "Aguardando o Fiscal" in html and "Liberação pelo Fiscal" in html
    assert rob.get(f"/tarefas/{nf['id']}").status_code == 403          # tarefa de outro setor
    assert carlos.get(f"/tarefas/{conc['id']}").status_code == 403
    assert carlos.get("/tarefas/setor/CONTABIL").status_code == 403
    acao(rob, conc["id"], "INICIAR")                                   # pode adiantar, com aviso
    assert "aguardando o Fiscal" in [e["detalhe"] for e in consulta(app, "SELECT detalhe FROM tarefa_eventos "
                                                                         "WHERE acao = 'INICIOU'")]
    # Fiscal conclui o Lançamento de NF -> Contábil é avisado no sino
    acao(carlos, nf["id"], "ENVIAR")
    acao(ana, nf["id"], "APROVAR")
    html = rob.get(f"/tarefas/{conc['id']}").get_data(as_text=True)
    assert "Aguardando o Fiscal" not in html
    assert "Fiscal liberou ALFA COMERCIO – 10/2026: pode seguir com Conciliação" in rob.get("/tarefas").get_data(as_text=True)
    lista = rob.get("/tarefas/setor/CONTABIL?situacao=AGUARDANDO_FISCAL").get_data(as_text=True)
    assert "ALFA COMERCIO" not in lista.split("<tbody>")[1] and "BETA INDUSTRIA" in lista.split("<tbody>")[1]


def test_carteira_leva_as_tarefas_abertas(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    admin.get("/")
    feita = tarefa_de(app, "22222222000122", "Lançamento de NF")
    acao(carlos, feita["id"], "ENVIAR")
    acao(ana, feita["id"], "APROVAR")
    tok = csrf(admin, "/empresas")
    admin.post("/carteira/transferir", data={"csrf": tok, "departamento": "FISCAL", "de": ids["carlos"], "para": ids["ana"]})
    abertas = consulta(app, "SELECT responsavel_id FROM tarefas WHERE departamento = 'FISCAL' AND status <> 'CONCLUIDA'")
    assert abertas and {a["responsavel_id"] for a in abertas} == {ids["ana"]}
    assert consulta(app, "SELECT responsavel_id FROM tarefas WHERE id = ?", feita["id"])[0]["responsavel_id"] == ids["carlos"]
    assert "Responsável alterado" in ana.get(f"/tarefas/{tarefa_de(app, '11111111000111', 'Lançamento de NF')['id']}").get_data(as_text=True)


def test_telas_sino_prazo_e_indicadores(ctx):
    app, rel = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    admin.get("/")
    rel.t = dt.datetime(2026, 11, 9, 9, 0, 0)                  # véspera do prazo do Lançamento de NF (10/11)
    c2 = app.test_client()
    entrar(c2, "SenhaPropria#1", "carlos")
    html = c2.get("/tarefas").get_data(as_text=True)
    assert "Lançamento de NF – ALFA COMERCIO vence em 1 dia(s)" in html
    assert "tarefa(s) da competência 10/2026 com você ainda não iniciadas" in html
    rel.t = dt.datetime(2026, 11, 12, 9, 0, 0)
    c3 = app.test_client()
    entrar(c3, "SenhaPropria#1", "carlos")
    html = c3.get("/tarefas").get_data(as_text=True)
    assert 'id="atrasadas"' in html and "atrasada (10/2026)" in html
    matriz = c3.get("/tarefas/setor/FISCAL?visao=matriz").get_data(as_text=True)
    assert "Lançamento de NF" in matriz and "Só Simples" in matriz and "tabela-matriz" in matriz
    a2 = app.test_client()
    entrar(a2)
    vg = a2.get("/").get_data(as_text=True)
    # Visão Geral em blocos (01/12/2026): competência no cabeçalho e bloco "Atrasadas" com o total
    assert 'Competência em trabalho <strong class="vg-num">10/2026</strong>' in vg and "Tarefas da competência" in vg
    atrasadas = vg.split('<span class="vg-kpi-rot">Atrasadas</span>', 1)[1].split("</a>", 1)[0]
    assert 'class="vg-num vg-kpi-n">0<' not in atrasadas and "precisam de atenção" in atrasadas
    assert "Gerar tarefas da competência" in a2.get("/configuracoes").get_data(as_text=True)
    tok = csrf(a2, "/configuracoes")
    a2.post("/feriados", data={"csrf": tok, "data": "2026-12-25", "descricao": "Natal"})
    assert consulta(app, "SELECT descricao FROM feriados")[0]["descricao"] == "Natal"
    assert c3.post("/feriados", data={"csrf": csrf(c3, "/tarefas"), "data": "2026-12-24", "descricao": "x"}).status_code == 403


def test_competencia_inicial_da_implantacao(ctx):
    app, _ = ctx   # 17/11/2026: sem configuração a competência em trabalho seria 10/2026
    admin = admin_logado(app)
    tok = csrf(admin, "/configuracoes")
    r = admin.post("/tarefas/inicio", data={"csrf": tok, "competencia": "2026-11"})
    assert "a partir da competência 11/2026" in admin.get(r.headers["Location"]).get_data(as_text=True)
    preparar(app, admin)
    comps = {r["competencia"] for r in consulta(app, "SELECT DISTINCT competencia FROM tarefas")}
    assert comps == {"2026-11"}
    prazo = consulta(app, "SELECT t.prazo FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id "
                          "WHERE m.nome = 'Lançamento de NF' LIMIT 1")[0]["prazo"]
    assert prazo == "2026-12-10"
    assert "competência 11/2026" in admin.get("/tarefas/setor/FISCAL").get_data(as_text=True)
    admin.post("/tarefas/inicio", data={"csrf": tok, "competencia": ""})
    assert db.ler_parametro(db.conectar(app.config["CAMINHO_DB"]), "tarefas_inicio") == ""


def test_minhas_tarefas_filtros_rapidos_e_ordenacao(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    admin.get("/")
    t = tarefa_de(app, "11111111000111", "Lançamento de NF")
    acao(carlos, t["id"], "INICIAR")
    acao(carlos, t["id"], "ENVIAR")

    def secoes(html):
        return re.findall(r'<section class="bloco" id="([a-z_]+)"', html)

    todas = carlos.get("/tarefas").get_data(as_text=True)
    assert 'class="filtros-rapidos"' in todas and "Minhas em revisão · 1" in todas
    assert {"atrasadas", "em_revisao"} <= set(secoes(todas))                         # sem filtro: todas as seções
    assert secoes(carlos.get("/tarefas?ver=em_revisao").get_data(as_text=True)) == ["em_revisao"]
    assert len(secoes(carlos.get("/tarefas?ver=inexistente").get_data(as_text=True))) >= 2   # inválido = todas
    assert "Nada neste filtro agora" in carlos.get("/tarefas?ver=devolvidas").get_data(as_text=True)
    # ordenação: por empresa BETA antes de DELTA; o filtro escolhido é mantido nos links de ordenação
    atr = carlos.get("/tarefas?ver=atrasadas&ordem=empresa").get_data(as_text=True)
    corpo = atr.split('id="atrasadas"')[1]
    assert corpo.index("BETA INDUSTRIA") < corpo.index("DELTA SEM REGIME")
    assert 'href="/tarefas?ver=atrasadas&amp;ordem=obrigacao"' in atr
    assert carlos.get("/tarefas?ordem=xyz").status_code == 200
