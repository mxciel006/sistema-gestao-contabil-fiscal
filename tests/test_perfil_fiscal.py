"""Obrigações do Fiscal pelo perfil da empresa (27/11/2026): vencimento legal x prazo interno, local/característica/
vigência, ajuste por empresa, "não se aplica" herdado, feriados por esfera, prévia e permissões. Dados fictícios."""
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import db, fiscal_carga, perfil_fiscal as pf  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401

M = dict(tipo_prazo="DIA", dia_prazo=10, meses_apos=1, dia_nao_util="MANTER", margem_dias=0)


def test_tipos_de_vencimento_e_margem():
    fer = {"2027-01-01"}
    assert pf.datas(dict(M, tipo_prazo="ULTIMO_DIA_UTIL", margem_dias=2), "2026-11", fer) == ("2026-12-31", "2026-12-29")
    # 5º dia útil do 2º mês seguinte, com o feriado de 1º/01
    assert pf.datas(dict(M, tipo_prazo="DIA_UTIL", dia_prazo=5, meses_apos=2), "2026-11", fer)[0] == "2027-01-08"
    # dia 2 num sábado: posterga para segunda (1º/01 é feriado na contagem da margem)
    assert pf.datas(dict(M, dia_prazo=2, meses_apos=2, dia_nao_util="POSTERGAR", margem_dias=2), "2026-11", fer) == \
        ("2027-01-04", "2026-12-30")
    assert pf.datas(dict(M, dia_prazo=20, dia_nao_util="ANTECIPAR"), "2026-11", fer)[0] == "2026-12-18"   # domingo
    assert pf.datas(dict(M, tipo_prazo="ULTIMO_DIA", meses_apos=2, dia_nao_util="POSTERGAR"), "2026-11", fer)[0] == "2027-02-01"
    assert pf.datas(dict(M, dia_prazo=30), "2027-01", fer)[0] == "2027-02-28"       # fevereiro: último dia
    assert pf.datas(dict(M, dia_prazo=None), "2026-11", fer) == (None, None)
    assert pf.datas(M, "2026-11", fer, dia_proprio=15)[0] == "2026-12-15"


def test_feriados_padrao_e_calendario_por_esfera():
    datas = {(d, uf, mun): desc for d, desc, uf, mun in fiscal_carga.feriados_padrao([2026, 2027])}
    assert ("2026-04-03", "", "") in datas and ("2026-02-17", "", "") in datas     # Sexta-feira Santa e Carnaval
    assert ("2027-03-26", "", "") in datas and ("2027-05-27", "", "") in datas     # Páscoa 2027 = 28/03
    assert ("2026-07-09", "SP", "") in datas and ("2026-01-25", "SP", "SAO PAULO") in datas


def _empresa(**kw):
    base = {"cnpj": "1", "regime": "SIMPLES", "uf": "MG", "municipio": "POUSO ALEGRE", "caracteristicas": ""}
    base.update(kw)
    return base


def test_quem_recebe_pelo_perfil():
    m = {"regimes": "PRESUMIDO,REAL", "locais": "MG", "exceto_locais": "", "exige": "ICMS",
         "vigencia_inicio": None, "vigencia_fim": "2026-12"}
    assert pf.no_perfil(m, _empresa(regime="REAL", caracteristicas="ICMS"), "2026-11")
    assert not pf.no_perfil(m, _empresa(regime="REAL"), "2026-11")                        # sem a característica
    assert not pf.no_perfil(m, _empresa(regime="SIMPLES", caracteristicas="ICMS"), "2026-11")
    assert not pf.no_perfil(m, _empresa(regime="REAL", uf="SP", caracteristicas="ICMS"), "2026-11")
    assert pf.na_vigencia(m, "2026-12") and not pf.na_vigencia(m, "2027-01")
    iss = {"regimes": "", "locais": "", "exceto_locais": "SP/SAO PAULO", "exige": ""}
    assert pf.no_perfil(iss, _empresa(uf="SP", municipio="TAUBATE"), "2026-11")
    assert not pf.no_perfil(iss, _empresa(uf="SP", municipio="São Paulo"), "2026-11")
    assert pf.decidir(m, _empresa(), "2026-11", {"modo": "SEMPRE"})[0]
    assert not pf.decidir(iss, _empresa(), "2026-11", {"modo": "NUNCA"})[0]


def _preparar(app):
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE empresas SET ativa = 0")
    for cnpj, nome, reg, uf, mun, cars in [("11111111000111", "ALFA", "SIMPLES", "MG", "POUSO ALEGRE", "ICMS"),
                                           ("22222222000122", "BETA", "REAL", "SP", "SAO PAULO", "ICMS,EFD_ICMS_IPI"),
                                           ("33333333000133", "GAMA", "PRESUMIDO", "MG", "EXTREMA", "")]:
        con.execute("INSERT INTO empresas (cnpj, nome, apelido, ativa, regime, uf, municipio, caracteristicas, setor_fiscal, "
                    "setor_contabil, setor_dp) VALUES (?, ?, ?, 1, ?, ?, ?, ?, 1, 1, 1)", (cnpj, nome, nome, reg, uf, mun, cars))
    assert fiscal_carga.carregar_modelos(con, "teste", db.agora_txt()) == len(fiscal_carga.MODELOS)
    assert fiscal_carga.carregar_modelos(con, "teste", db.agora_txt()) == 0            # idempotente
    fiscal_carga.carregar_feriados(con, (2026, 2027))
    con.close()


def _fechamento_de(con, cnpj, comp="2026-11"):
    return con.execute("SELECT t.* FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id WHERE m.papel = 'FECHAMENTO' "
                       "AND t.empresa = ? AND t.competencia = ? AND t.arquivada_em IS NULL", (cnpj, comp)).fetchone()


def _etapas(con, tid):
    return con.execute("SELECT * FROM tarefa_etapas WHERE tarefa_id = ? ORDER BY ordem", (tid,)).fetchall()


def test_previa_ajuste_e_fechamento_por_empresa(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    _preparar(app)
    html = admin.get("/obrigacoes/previa?departamento=FISCAL&competencia=2026-11").get_data(as_text=True)
    assert "Prévia das obrigações" in html and "ICMS CPR 1200 (SP)" in html
    assert consulta(app, "SELECT COUNT(*) n FROM tarefas")[0]["n"] == 0                 # prévia não grava
    con = db.conectar(app.config["CAMINHO_DB"])
    p = pf.previa(con, "FISCAL", "2026-11")
    por = {x["m"]["nome"]: x["qtd"] for x in p["por_modelo"]}
    assert por["ICMS CPR 1200 (SP)"] == 1 and por["ICMS (MG)"] == 0 and por["DeSTDA"] == 1
    assert por["ISS (São Paulo capital)"] == 1 and por["ISSQN"] == 2 and por["CBS"] == 0 and por["PIS e Cofins"] == 2
    beta_icms = next(x for x in p["linhas"] if x["m"]["nome"] == "ICMS CPR 1200 (SP)")
    assert (beta_icms["vencimento"], beta_icms["prazo"]) == ("2026-12-21", "2026-12-17")
    con.execute("UPDATE modelos_obrigacao SET ativo = 1 WHERE departamento = 'FISCAL'")
    con.close()

    # ajuste: GAMA passa a ter o ICMS de MG com dia próprio; ALFA nunca tem a DeSTDA
    mid = {r["nome"]: r["id"] for r in consulta(app, "SELECT id, nome FROM modelos_obrigacao")}
    tok = csrf(admin, "/empresas/33333333000133")
    r = admin.post(f"/empresas/33333333000133/obrigacoes/{mid['ICMS (MG)']}",
                   data={"csrf": tok, "modo": "SEMPRE", "motivo": "", "dia_proprio": ""})
    assert "Informe o motivo" in admin.get(r.headers["Location"]).get_data(as_text=True)
    admin.post(f"/empresas/33333333000133/obrigacoes/{mid['ICMS (MG)']}",
               data={"csrf": tok, "modo": "SEMPRE", "motivo": "regime especial", "dia_proprio": "12"})
    admin.post(f"/empresas/11111111000111/obrigacoes/{mid['DeSTDA']}",
               data={"csrf": tok, "modo": "NUNCA", "motivo": "sem movimento de ICMS"})
    con = db.conectar(app.config["CAMINHO_DB"])
    s = fiscal_carga.converter_fechamento(con, "teste", dt.date(2026, 12, 5))     # competência em trabalho 11/2026
    assert s["criadas"] == 3 and s["arquivadas"] == 0
    from sistema_web import tarefas
    tarefas.gerar(con, "2026-11")                                                   # idempotente
    for cnpj in ("11111111000111", "22222222000122", "33333333000133"):             # 1 tarefa por empresa
        assert con.execute("SELECT COUNT(*) FROM tarefas WHERE empresa = ? AND competencia = '2026-11' "
                           "AND arquivada_em IS NULL", (cnpj,)).fetchone()[0] == 1
    gama = _fechamento_de(con, "33333333000133")
    ets = _etapas(con, gama["id"])
    icms = next(e for e in ets if e["nome"] == "ICMS (MG)")
    assert (icms["vencimento"], icms["prazo"]) == ("2026-12-11", "2026-12-09")      # dia 12 = sábado -> antecipa
    assert [e["vencimento"] for e in ets] == sorted(e["vencimento"] for e in ets)    # ordem de vencimento
    assert (gama["prazo"], gama["vencimento"]) == (ets[0]["prazo"], ets[0]["vencimento"])
    alfa = _fechamento_de(con, "11111111000111")
    assert "DeSTDA" not in {e["nome"] for e in _etapas(con, alfa["id"])}
    assert consulta(app, "SELECT COUNT(*) n FROM empresa_obrigacoes_hist")[0]["n"] == 2
    con.close()
    ficha = admin.get("/empresas/33333333000133").get_data(as_text=True)
    assert "Obrigações fiscais" in ficha and "regime especial" in ficha
    html = admin.get(f"/tarefas/{gama['id']}").get_data(as_text=True)
    etapa = html.split(f'id="etapa-{icms["id"]}"', 1)[1].split("</li>", 1)[0]
    interno = 'Prazo interno <time datetime="2026-12-09">09/12</time>'
    legal = 'Vencimento legal <time datetime="2026-12-11">11/12/2026</time>'
    assert "Fechamento Fiscal" in html and etapa.index(interno) < etapa.index(legal)
    assert "próxima" in html and "Concluir sem revisão" not in html


def test_etapa_move_prazo_herda_e_libera_contabil(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    _preparar(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE modelos_obrigacao SET ativo = 1 WHERE departamento = 'FISCAL'")
    fiscal_carga.converter_fechamento(con, "teste", dt.date(2026, 12, 5))
    from sistema_web import tarefas
    alfa = _fechamento_de(con, "11111111000111")
    ets = _etapas(con, alfa["id"])
    pg = next(e for e in ets if e["nome"] == "PGDAS-D e DAS")
    reinf = next(e for e in ets if e["nome"] == "EFD-Reinf")
    assert tarefas._pendencias_fiscais(con)[("11111111000111", "2026-11")] == 1      # Contábil aguardando o Fiscal
    con.close()

    def mexer(eid, acao_):
        tok = csrf(admin, f"/tarefas/{alfa['id']}")
        admin.post(f"/tarefas/{alfa['id']}/etapa", data={"csrf": tok, "etapa_id": eid, "acao": acao_})
    primeira = ets[0]
    mexer(primeira["id"], "CONCLUIR")
    t = consulta(app, "SELECT prazo, status FROM tarefas WHERE id = ?", alfa["id"])[0]
    assert t["status"] == "ANDAMENTO" and t["prazo"] == ets[1]["prazo"]               # card vai para o próximo prazo
    mexer(pg["id"], "CONCLUIR")
    mexer(reinf["id"], "NAO_APLICA")
    con = db.conectar(app.config["CAMINHO_DB"])
    assert tarefas._pendencias_fiscais(con).get(("11111111000111", "2026-11"), 0) == 0  # liberado pela etapa
    tarefas.gerar(con, "2026-12")
    dez = _fechamento_de(con, "11111111000111", "2026-12")
    reinf12 = next(e for e in _etapas(con, dez["id"]) if e["nome"] == "EFD-Reinf")
    assert reinf12["situacao"] == "NAO_SE_APLICA"                                      # herdado
    # característica marcada depois: a etapa entra no fechamento aberto
    con.execute("UPDATE empresas SET caracteristicas = 'ICMS,IPI' WHERE cnpj = '11111111000111'")
    tarefas.gerar(con, "2026-12")
    assert "IPI" in {e["nome"] for e in _etapas(con, dez["id"])}
    con.close()


def test_conversao_arquiva_tarefas_por_obrigacao(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    _preparar(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE modelos_obrigacao SET ativo = 1, papel = 'TAREFA' WHERE departamento = 'FISCAL'")
    from sistema_web import tarefas
    tarefas.gerar(con, "2026-11")
    antigas = con.execute("SELECT COUNT(*) FROM tarefas").fetchone()[0]
    pg = con.execute("SELECT t.id FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id WHERE m.nome = "
                     "'PGDAS-D e DAS' AND t.empresa = '11111111000111'").fetchone()
    con.execute("UPDATE tarefas SET status = 'CONCLUIDA', concluida_em = '2026-12-01 10:00:00', atualizado_por = 'Ana' "
                "WHERE id = ?", (pg["id"],))
    s = fiscal_carga.converter_fechamento(con, "teste", dt.date(2026, 12, 5))
    assert s["arquivadas"] == antigas and s["criadas"] == 3 and s["levadas"] == 1
    assert fiscal_carga.converter_fechamento(con, "teste", dt.date(2026, 12, 5))["arquivadas"] == 0   # idempotente
    alfa = _fechamento_de(con, "11111111000111")
    e = next(x for x in _etapas(con, alfa["id"]) if x["nome"] == "PGDAS-D e DAS")
    assert (e["situacao"], e["por"]) == ("CONCLUIDA", "Ana")
    con.close()
    assert len(tarefas_listadas := consulta(app, "SELECT id FROM tarefas WHERE arquivada_em IS NULL")) == 3
    html = admin.get("/tarefas/setor/FISCAL?competencia=2026-11").get_data(as_text=True)
    assert html.count("Fechamento Fiscal") >= 3 and "PGDAS-D e DAS</a>" not in html
    assert tarefas_listadas


def test_nao_se_aplica_da_tarefa_e_permissoes(ctx):
    """'Não se aplica' na tarefa inteira continua valendo para modelos que geram tarefa própria (papel TAREFA)."""
    app, _ = ctx
    admin = admin_logado(app)
    _preparar(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE modelos_obrigacao SET ativo = 1, papel = 'TAREFA' WHERE departamento = 'FISCAL'")
    from sistema_web import tarefas
    tarefas.gerar(con, "2026-11")
    t = con.execute("SELECT t.id FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id WHERE m.nome = 'EFD-Reinf' "
                    "AND t.empresa = '11111111000111'").fetchone()
    nao_cond = con.execute("SELECT t.id FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id "
                           "WHERE m.nome = 'PGDAS-D e DAS'").fetchone()
    con.close()
    tok = csrf(admin, f"/tarefas/{t['id']}")
    assert "Não se aplica nesta competência" in admin.get(f"/tarefas/{t['id']}").get_data(as_text=True)
    assert "Não se aplica nesta competência" not in admin.get(f"/tarefas/{nao_cond['id']}").get_data(as_text=True)
    admin.post(f"/tarefas/{t['id']}/acao", data={"csrf": tok, "acao": "NAO_APLICA", "texto": "sem fatos"})
    assert consulta(app, "SELECT status, nao_se_aplica FROM tarefas WHERE id = ?", t["id"])[0]["nao_se_aplica"] == 1
    con = db.conectar(app.config["CAMINHO_DB"])
    tarefas.gerar(con, "2026-12")
    novo = con.execute("SELECT t.* FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id WHERE m.nome = 'EFD-Reinf' "
                       "AND t.empresa = '11111111000111' AND t.competencia = '2026-12'").fetchone()
    con.close()
    assert (novo["status"], novo["nao_se_aplica"]) == ("CONCLUIDA", 1)                # herdado
    admin.post(f"/tarefas/{novo['id']}/acao", data={"csrf": tok, "acao": "VOLTAR_APLICA"})
    assert consulta(app, "SELECT status, nao_se_aplica FROM tarefas WHERE id = ?", novo["id"])[0]["status"] == "PENDENTE"

    # colaborador do Fiscal vê o perfil, mas não altera; não abre a prévia
    rui = colaborador_logado(app, admin, "Rui Fiscal", "ruif", "FISCAL")
    ficha = rui.get("/empresas/11111111000111").get_data(as_text=True)
    assert "Obrigações fiscais" in ficha and "Salvar perfil fiscal" not in ficha
    tok = csrf(rui, "/empresas/11111111000111")
    assert rui.post("/empresas/11111111000111/perfil-fiscal", data={"csrf": tok, "uf": "SP"}).status_code == 403
    assert rui.get("/obrigacoes/previa?departamento=FISCAL").status_code == 403
    tok = csrf(admin, "/empresas/11111111000111")
    admin.post("/empresas/11111111000111/perfil-fiscal",
               data={"csrf": tok, "uf": "SP", "municipio": "Taubaté", "caracteristicas": ["IPI", "XX"]})
    e = consulta(app, "SELECT uf, municipio, caracteristicas FROM empresas WHERE cnpj = '11111111000111'")[0]
    assert (e["uf"], e["municipio"], e["caracteristicas"]) == ("SP", "TAUBATÉ", "IPI")


def test_feriado_por_esfera_na_tela(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    tok = csrf(admin, "/configuracoes")
    admin.post("/feriados", data={"csrf": tok, "data": "2026-12-08", "descricao": "Imaculada", "uf": "MG",
                                  "municipio": "Pouso Alegre"})
    admin.post("/feriados", data={"csrf": tok, "data": "2026-12-08", "descricao": "Nacional teste"})
    f = consulta(app, "SELECT * FROM feriados ORDER BY id")
    assert [(x["uf"], x["municipio"]) for x in f] == [("MG", "POUSO ALEGRE"), ("", "")]
    con = db.conectar(app.config["CAMINHO_DB"])
    cal = pf.Calendario(con)
    assert "2026-12-08" in cal.para("FEDERAL", "MG", "POUSO ALEGRE")       # o nacional vale para todos
    con.execute("DELETE FROM feriados WHERE uf = ''")
    cal = pf.Calendario(con)
    con.close()
    assert "2026-12-08" in cal.para("MUNICIPAL", "MG", "Pouso Alegre")
    assert "2026-12-08" not in cal.para("ESTADUAL", "MG", "POUSO ALEGRE")
    admin.post(f"/feriados/{f[0]['id']}/excluir", data={"csrf": tok})
    assert consulta(app, "SELECT COUNT(*) n FROM feriados")[0]["n"] == 0


def test_pops_das_etapas_existem():
    nomes = {m["nome"] for m in fiscal_carga.MODELOS}
    ligados = {n for lista in fiscal_carga.POPS_ETAPAS.values() for n in lista}
    assert nomes == ligados                                           # toda obrigação tem "Como fazer"
