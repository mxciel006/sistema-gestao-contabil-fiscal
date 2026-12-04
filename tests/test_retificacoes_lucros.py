"""Alerta de retificação do Fiscal e Distribuição de Lucros ligada à etapa [Lucros] (04/12/2026)."""
import sqlite3
from contextlib import closing

import pytest

from sistema_web import db, lucros
from test_etapas_web import BETA, RP, etapas_de, instalar_e_gerar, mexer
from test_lucros import distribuicao_exemplo
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: F401
from test_tarefas_web import preparar, tarefa_de


def _fechamento_fiscal(app):
    """Tarefa do Fiscal de BETA como Fechamento, com uma etapa de obrigação que tem o alerta (ICMS)."""
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        con.execute("UPDATE modelos_obrigacao SET papel = 'FECHAMENTO' WHERE nome = 'Lançamento de NF'")
        mid = con.execute("INSERT INTO modelos_obrigacao (departamento, nome, periodicidade, meses_apos, dia_nao_util, "
                          "papel, retificacao, ativo, criado_em) VALUES ('FISCAL', 'ICMS (MG)', 'MENSAL', 1, "
                          "'MANTER', 'ETAPA', 'ICMS', 0, '2026-10-01 00:00:00')").lastrowid
        sem = con.execute("INSERT INTO modelos_obrigacao (departamento, nome, periodicidade, meses_apos, dia_nao_util, "
                          "papel, ativo, criado_em) VALUES ('FISCAL', 'DIRBI', 'MENSAL', 1, 'MANTER', 'ETAPA', 0, "
                          "'2026-10-01 00:00:00')").lastrowid
    tid = tarefa_de(app, BETA, "Lançamento de NF")["id"]
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        eid = con.execute("INSERT INTO tarefa_etapas (tarefa_id, ordem, nome, situacao, modelo_id) "
                          "VALUES (?, 1, 'ICMS (MG)', 'CONCLUIDA', ?)", (tid, mid)).lastrowid
        eid_sem = con.execute("INSERT INTO tarefa_etapas (tarefa_id, ordem, nome, situacao, modelo_id) "
                              "VALUES (?, 2, 'DIRBI', 'PENDENTE', ?)", (tid, sem)).lastrowid
    return tid, eid, eid_sem


def test_alerta_de_retificacao(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    instalar_e_gerar(app, admin)
    ftid, eid, eid_sem = _fechamento_fiscal(app)
    ctid = tarefa_de(app, BETA, RP)["id"]
    fiscal, contabil = f"/tarefas/{ftid}", f"/tarefas/{ctid}"
    descricao = "EFD retificada: inclusão de 3 notas de entrada"

    def sinalizar(cliente, etapa=eid, texto=descricao, **extra):
        return cliente.post(fiscal + "/retificacao", data=dict({
            "csrf": csrf(cliente, "/tarefas"), "etapa_id": etapa, "tributo": "ICMS", "competencia": "2026-10",
            "descricao": texto, "valor_anterior": "1.000,00", "valor_novo": "1.250,50"}, **extra))

    def registros():
        return consulta(app, "SELECT * FROM retificacoes_fiscal ORDER BY id")

    # botão só na etapa com o alerta ligado no modelo, e mesmo com a etapa já concluída
    html = carlos.get(fiscal).get_data(as_text=True)
    assert html.count("botao-retificacao") == 1
    sinalizar(carlos, etapa=eid_sem)
    sinalizar(ana)                                 # Fiscal sem a empresa na carteira
    sinalizar(carlos, texto="curto")
    sinalizar(carlos, competencia="2024-01")       # fora das 12 competências
    assert not registros()
    sinalizar(carlos)
    sinalizar(carlos)                              # uma aberta por empresa + competência + tributo
    r = registros()
    assert len(r) == 1 and r[0]["valor_anterior"] == 100000 and r[0]["valor_novo"] == 125050
    assert consulta(app, "SELECT id FROM chat_mensagens WHERE texto LIKE ? AND autor_id = ?",
                    f"%RETIFICAÇÃO DE ICMS%{descricao}%", ids["carlos"])
    # aviso de alto contraste para o Contábil: tarefa, ficha, painel, Minhas tarefas e sino
    for rota in (contabil, f"/empresas/{BETA}", "/departamento/CONTABIL", "/tarefas"):
        pagina = rob.get(rota, follow_redirects=True).get_data(as_text=True)
        assert 'class="retif-alerta"' in pagina and descricao in pagina, rota
        assert pagina.index("<h1") < pagina.index('class="retif-alerta"'), rota
    assert "Retificação de ICMS" in rob.get("/", follow_redirects=True).get_data(as_text=True)
    assert "Retificação – aguardando Contábil" in carlos.get(fiscal).get_data(as_text=True)
    # não trava etapa do Contábil
    provisiona = etapas_de(app, ctid)[5]
    assert provisiona["nome"] == "Provisiona ICMS"
    mexer(rob, ctid, provisiona["id"], "CONCLUIR")
    assert etapas_de(app, ctid)[5]["situacao"] == "CONCLUIDA"
    # ciência: só o Contábil (responsável, coordenador ou Admin)
    rid = registros()[0]["id"]
    carlos.post(f"/retificacoes/{rid}/ciencia", data={"csrf": csrf(carlos, fiscal), "texto": ""})
    assert registros()[0]["situacao"] == "ABERTA"
    dp = colaborador_logado(app, admin, "Pessoa DP", "pessoadp", "DP")
    assert dp.post(f"/retificacoes/{rid}/ciencia", data={"csrf": csrf(dp, "/tarefas"), "texto": ""}).status_code == 403
    rob.post(f"/retificacoes/{rid}/ciencia", data={"csrf": csrf(rob, contabil), "texto": "Provisão ajustada"})
    assert registros()[0]["situacao"] == "CIENTE" and registros()[0]["comentario"] == "Provisão ajustada"
    assert 'class="retif-alerta"' not in rob.get(contabil).get_data(as_text=True)
    assert "Contábil ciente" in carlos.get("/", follow_redirects=True).get_data(as_text=True)
    assert "Retificações do Fiscal encerradas" in rob.get(f"/empresas/{BETA}").get_data(as_text=True)
    # histórico somente-inclusão e dados fixos
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        for sql in ("UPDATE retificacoes_fiscal SET comentario = 'x'", "DELETE FROM retificacoes_fiscal",
                    "UPDATE retificacao_fiscal_eventos SET texto = 'x'", "DELETE FROM retificacao_fiscal_eventos"):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql)
    # cancelar (sinalizado por engano): quem sinalizou, motivo obrigatório
    sinalizar(carlos, tributo="PIS_COFINS")
    rid = registros()[-1]["id"]
    assert registros()[-1]["tributo"] == "PIS_COFINS"
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("UPDATE retificacoes_fiscal SET descricao = 'x' WHERE id = ?", (rid,))
    rob.post(f"/retificacoes/{rid}/cancelar", data={"csrf": csrf(rob, contabil), "texto": "engano"})
    assert registros()[-1]["situacao"] == "ABERTA"
    carlos.post(f"/retificacoes/{rid}/cancelar", data={"csrf": csrf(carlos, fiscal), "texto": ""})
    assert registros()[-1]["situacao"] == "ABERTA"
    carlos.post(f"/retificacoes/{rid}/cancelar", data={"csrf": csrf(carlos, fiscal), "texto": "empresa errada"})
    assert registros()[-1]["situacao"] == "CANCELADA"
    acoes = [e["acao"] for e in consulta(app, "SELECT acao FROM retificacao_fiscal_eventos ORDER BY id")]
    assert acoes == ["SINALIZOU", "CIENTE", "SINALIZOU", "CANCELOU"]


def test_modelo_liga_o_alerta(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    tok = csrf(admin, "/obrigacoes")
    base = {"csrf": tok, "departamento": "FISCAL", "nome": "EFD teste", "periodicidade": "MENSAL", "papel": "ETAPA"}
    admin.post("/obrigacoes/salvar", data=dict(base, retificacao="ICMS"))
    assert consulta(app, "SELECT retificacao FROM modelos_obrigacao WHERE nome = 'EFD teste'")[0]["retificacao"] == "ICMS"
    r = admin.post("/obrigacoes/salvar", data=dict(base, nome="Outra", retificacao="IPI"))
    assert not consulta(app, "SELECT id FROM modelos_obrigacao WHERE nome = 'Outra'")
    admin.post("/obrigacoes/salvar", data=dict(base, departamento="CONTABIL", nome="Contábil X", retificacao="ICMS"))
    assert consulta(app, "SELECT retificacao FROM modelos_obrigacao WHERE nome = 'Contábil X'")[0]["retificacao"] is None
    assert r.status_code == 302


def _lote(app, comp="2026-10", reinf=True):
    d = distribuicao_exemplo()
    d.update(empresa=BETA, competencia=comp)
    if not reinf:
        for s in d["socios"]:
            s["irrf"] = 100
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        return lucros.salvar(con, dict(d, anterior=None), "teste")


def test_distribuicao_de_lucros_na_etapa(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    instalar_e_gerar(app, admin)
    tid = tarefa_de(app, BETA, RP)["id"]
    etapa = etapas_de(app, tid)[1]
    assert etapa["nome"] == "Reinf / Distribuição de Lucros" and etapa["lucros"] == 1
    tarefa = f"/tarefas/{tid}"
    html = rob.get(tarefa).get_data(as_text=True)
    assert "Fazer a distribuição" in html and f"empresa={BETA}" in html and "comp=2026-10" in html
    assert 'value="2026-10"' in rob.get(f"/contabil/calculos?aba=lucros&empresa={BETA}&comp=2026-10").get_data(as_text=True)

    did = _lote(app)
    html = rob.get(tarefa).get_data(as_text=True)
    assert f"Lote nº {did}" in html and "Falta importar" in html
    mexer(rob, tid, etapa["id"], "CONCLUIR")                      # trava: falta importar no ERP
    assert etapas_de(app, tid)[1]["situacao"] == "PENDENTE"

    def marcar(cliente, lote, acao, volta=""):
        return cliente.post(f"/contabil/lucros/{lote}/importacao", data={
            "csrf": csrf(cliente, "/tarefas"), "acao": acao, "volta": volta})

    carlos_ok = marcar(carlos, did, "LANCTOS").status_code     # Fiscal não mexe
    assert carlos_ok == 403
    marcar(rob, did, "LANCTOS")
    assert consulta(app, "SELECT lanctos_importado_por FROM distribuicoes_lucros WHERE id = ?", did)[0][
        "lanctos_importado_por"] == "Roberto Dias"
    assert etapas_de(app, tid)[1]["situacao"] == "PENDENTE"      # falta a Reinf
    marcar(rob, did, "DESFAZER_LANCTOS")
    marcar(rob, did, "LANCTOS")
    marcar(rob, did, "REINF", volta=tarefa)
    assert etapas_de(app, tid)[1]["situacao"] == "CONCLUIDA"     # tudo importado: etapa concluída sozinha
    pagina = rob.get(f"/contabil/lucros/{did}").get_data(as_text=True)
    assert "Importado no ERP" in pagina and "Reinf importada no Escrita Fiscal" in pagina
    assert "Distribuições de lucros" in rob.get(f"/empresas/{BETA}").get_data(as_text=True)
    # descarte: com importação marcada não descarta; reexportar descarta o anterior ainda não importado
    rob.post(f"/contabil/lucros/{did}/descartar", data={"csrf": csrf(rob, f"/contabil/lucros/{did}"),
                                                        "motivo": "valores errados"})
    assert consulta(app, "SELECT descartada_em FROM distribuicoes_lucros WHERE id = ?", did)[0]["descartada_em"] is None
    novo = _lote(app, "2026-09", reinf=False)
    outro = _lote(app, "2026-09", reinf=False)
    sit = {r["id"]: r for r in consulta(app, "SELECT * FROM distribuicoes_lucros WHERE competencia = '2026-09'")}
    assert sit[novo]["motivo_descarte"] == f"substituído pelo lote nº {outro}" and sit[outro]["descartada_em"] is None
    assert sit[outro]["reinf"] is None
    assert marcar(rob, outro, "REINF").status_code == 302
    assert consulta(app, "SELECT reinf_importado_em FROM distribuicoes_lucros WHERE id = ?", outro)[0][
        "reinf_importado_em"] is None
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        assert lucros.pendencias_importacao(con, BETA, "2026-09") == [f"lote nº {outro} (lanctos.txt)"]
        for sql in ("DELETE FROM distribuicoes_lucros", "UPDATE distribuicao_lucros_eventos SET detalhe = 'x'",
                    "DELETE FROM distribuicao_lucros_eventos"):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql)
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("UPDATE distribuicoes_lucros SET lanctos_importado_em = 'x' WHERE id = ?", (novo,))
    acoes = [r["acao"] for r in consulta(app, "SELECT acao FROM distribuicao_lucros_eventos WHERE distribuicao_id = ? "
                                              "ORDER BY id", did)]
    assert acoes == ["EXPORTOU", "LANCTOS_IMPORTADO", "LANCTOS_DESFEITO", "LANCTOS_IMPORTADO", "REINF_IMPORTADA"]


def test_selo_depende_do_fiscal_antes_do_pedido(ctx):
    """Etapas [Pede Fiscal]: contorno 'depende do Fiscal' desde o início; sólido 'aguardando Fiscal' após o pedido;
    verde após a liberação; volta ao contorno se o pedido for cancelado; some com a etapa concluída."""
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    instalar_e_gerar(app, admin)
    tid = tarefa_de(app, BETA, RP)["id"]
    tarefa = f"/tarefas/{tid}"
    nf = etapas_de(app, tid)[3]["id"]                       # Importa NF de serviços
    html = rob.get(tarefa).get_data(as_text=True)
    assert html.count(">depende do Fiscal</span>") == 4     # NF, Regera Fiscal, ICMS, PIS e COFINS
    li = html[html.index(f'id="etapa-{nf}"'):]
    assert li.index("Como fazer") if "Como fazer" in li[:li.index("</li>")] else True
    assert li.index("depende do Fiscal") < li.index("</li>")
    rob.post(tarefa + "/aguardar-fiscal", data={"csrf": csrf(rob, tarefa), "etapa_id": nf,
                                               "descricao": "Conferir as notas de serviço"})
    html = rob.get(tarefa).get_data(as_text=True)
    assert html.count(">depende do Fiscal</span>") == 3 and "pend-selo pend-ABERTA" in html
    pid = consulta(app, "SELECT id FROM pendencias_fiscal")[0]["id"]
    carlos.post(f"/pendencias-fiscal/{pid}/responder", data={"csrf": csrf(carlos, "/pendencias-fiscal"),
                                                             "acao": "LIBERAR", "texto": ""})
    html = rob.get(tarefa).get_data(as_text=True)
    assert "Concluído pelo Fiscal" in html and html.count(">depende do Fiscal</span>") == 3
    icms = etapas_de(app, tid)[5]["id"]
    mexer(rob, tid, icms, "CONCLUIR")
    assert rob.get(tarefa).get_data(as_text=True).count(">depende do Fiscal</span>") == 2
