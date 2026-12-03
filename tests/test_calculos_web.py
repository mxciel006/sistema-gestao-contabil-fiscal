"""Cálculos do Dep. Contábil (25/11/2026): item no menu do Contábil, abas e acesso só de quem vê o Contábil."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from test_sistema_web import admin_logado, colaborador_logado, consulta, ctx  # noqa: E402,F401


def test_calculos_menu_abas_e_permissao(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    html = admin.get("/contabil/calculos").get_data(as_text=True)
    for nome in ("Distribuição de lucros entre sócios", "calculos.js", "Copiar resultado", 'href="/contabil/calculos">Cálculos',
                 'id="calc-lucros" data-calc="lucros" '):
        assert nome in html
    assert 'data-calc="lucros" hidden' not in html and html.count('data-acao="limpar"') == 1
    # 03/12/2026: só Distribuição de Lucros; as outras ficam ocultas (nem desenhadas) e sem barra de abas
    assert 'aria-label="Calculadoras"' not in html and "modelo-linha-rateio" not in html
    for k in ("depreciacao", "juros", "rateio", "liquidez"):
        assert f'data-calc="{k}"' not in html
        antiga = admin.get(f"/contabil/calculos?aba={k}").get_data(as_text=True)   # link antigo -> primeira aba
        assert f'data-calc="{k}"' not in antiga and 'data-calc="lucros" hidden' not in antiga
    ana = colaborador_logado(app, admin, "Ana Contábil", "anac", "CONTABIL")
    assert ana.get("/contabil/calculos").status_code == 200
    assert "/contabil/calculos" in ana.get("/tarefas").get_data(as_text=True)
    fis = colaborador_logado(app, admin, "Fabio Fiscal", "fabiof", "FISCAL")
    assert fis.get("/contabil/calculos").status_code == 403
    assert "/contabil/calculos" not in fis.get("/tarefas").get_data(as_text=True)
    assert consulta(app, "SELECT 1 FROM acessos WHERE evento = 'ACESSO_NEGADO'")


def test_calculos_fiscal_e_dp(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    fis = admin.get("/fiscal/calculos").get_data(as_text=True)
    for nome in ("ICMS-ST por NF", "Confronto de NF-e", 'href="/fiscal/calculos">Cálculos',
                 'href="/dp/calculos">Cálculos', 'href="/contabil/calculos">Cálculos'):
        assert nome in fis
    # 03/12/2026: ICMS-ST por NF (aberta), Antecipação, Confronto de NF-e e DANFE em lote; DIFAL, ICMS-ST rápida, Simples e Retenções ocultas
    assert fis.count('<a class="ativo" href="/fiscal/calculos?aba=') + fis.count('<a class="" href="/fiscal/calculos?aba=') == 4 and 'data-aba="stnf" role="tab" aria-selected="true"' in fis
    assert 'data-calc="stnf" hidden' not in fis and 'data-calc="confronto" hidden' in fis and 'data-calc="antec" hidden' in fis and 'data-calc="danfe" hidden' in fis
    for k in ("difal", "st", "simples", "retencoes"):
        assert f'data-calc="{k}"' not in fis and f'data-aba="{k}"' not in fis
        antiga = admin.get(f"/fiscal/calculos?aba={k}").get_data(as_text=True)   # link antigo -> primeira aba
        assert 'data-aba="stnf" role="tab" aria-selected="true"' in antiga
    assert 'value="0,65"' not in fis and fis.count('data-acao="copiar"') == 2  # ICMS-ST por NF e Antecipação
    dp = admin.get("/dp/calculos?aba=ferias").get_data(as_text=True)
    for nome in ("Horas Extras e Adicional Noturno", "Férias", "13º Salário", "Encargos sobre Folha"):
        assert nome in dp
    assert 'id="calc-ferias" data-calc="ferias" >' in dp and 'id="calc-extras" data-calc="extras" hidden' in dp
    assert admin.get("/juridico/calculos").status_code == 404 and admin.get("/FISCAL/calculos").status_code == 404
    rui = colaborador_logado(app, admin, "Rui Pessoal", "ruip", "DP")
    assert rui.get("/dp/calculos").status_code == 200
    assert rui.get("/fiscal/calculos").status_code == 403 and rui.get("/contabil/calculos").status_code == 403
    menu = rui.get("/tarefas").get_data(as_text=True)
    assert "/dp/calculos" in menu and "/fiscal/calculos" not in menu


def test_escala_5x2_aba_e_excel(ctx):
    """01/12/2026: aba Escala 5x2 (calculadora "de planilha") e Excel genérico das calculadoras."""
    import io
    import json

    from openpyxl import load_workbook
    app, _ = ctx
    admin = admin_logado(app)
    html = admin.get("/dp/calculos?aba=escala").get_data(as_text=True)
    for trecho in ('id="calc-escala" data-calc="escala"', "Escala 5x2", "calc_planilha.js", "calc_escala.js",
                   'data-acao="excel"', 'data-acao="imprimir"', 'data-acao="exemplo"', "cp-modelo-cargos",
                   "cp-modelo-pessoas", "Demanda mínima por cargo", "Projeção do mês", "data-feriados="):
        assert trecho in html, trecho
    assert 'id="calc-extras" data-calc="extras" hidden' in html
    assert "calc_escala.js" not in admin.get("/fiscal/calculos").get_data(as_text=True)
    dados = {"titulo": "Escala 5x2", "arquivo": "Escala_5x2_2026-11", "abas": [
        {"nome": "Cobertura", "titulo": "3 – Cobertura", "info": ["Jornada semanal: 44h"],
         "colunas": ["Cargo", "Na escala", "Seg", "Situação"],
         "linhas": [["Caixa", "3", "2/2", "Coberto"], ["=1+1", "1", "1/1", "FALTA"]],
         "destaques": {"FALTA": "erro", "Coberto": "ok"}}]}
    with admin.session_transaction() as s:
        csrf = s["csrf"]
    r = admin.post("/dp/calculos/excel", data={"csrf": csrf, "dados": json.dumps(dados)})
    assert r.status_code == 200 and "Escala_5x2_2026-11.xlsx" in r.headers["Content-Disposition"]
    ws = load_workbook(io.BytesIO(r.data))["Cobertura"]
    valores = [[c.value for c in linha] for linha in ws.iter_rows()]
    assert ["Caixa", 3, "2/2", "Coberto"] in valores
    formula = [l for l in valores if l and l[-1] == "FALTA"][0]
    assert formula[0] == "=1+1" and ws.cell(6, 1).data_type == "s"   # texto do navegador nunca vira fórmula
    ruim = admin.post("/dp/calculos/excel", data={"csrf": csrf, "dados": json.dumps({"abas": []})})
    assert ruim.status_code == 400 and ruim.get_json()["erros"]
    assert admin.post("/dp/calculos/excel", data={"dados": json.dumps(dados)}).status_code in (400, 403)  # sem CSRF
    fis = colaborador_logado(app, admin, "Fabio Fiscal", "fabiof", "FISCAL")
    with fis.session_transaction() as s:
        csrf_f = s["csrf"]
    assert fis.post("/dp/calculos/excel", data={"csrf": csrf_f, "dados": json.dumps(dados)}).status_code == 403
    assert fis.get("/dp/calculos?aba=escala").status_code == 403


def test_icmsst_por_nf_aba_e_historico_mva(ctx):
    """01/12/2026: aba ICMS-ST por NF (CalculadoraMVA.xlsm no padrão de planilha) e histórico de MVA compartilhado."""
    import json
    app, _ = ctx
    admin = admin_logado(app)
    html = admin.get("/fiscal/calculos?aba=stnf").get_data(as_text=True)
    for trecho in ('id="calc-stnf" data-calc="stnf"', "ICMS-ST por NF", "icmsst_regras.js", "calc_icmsst.js",
                   "calc_planilha.js", 'data-acao="importar"', "data-xml", "data-dialogo", "Comparativo com o XML",
                   "Histórico de MVA", "Conferência por NF", 'data-kpi="recolher"'):
        assert trecho in html, trecho
    assert 'data-calc="st"' not in html   # ICMS-ST rápida oculta desde 03/12/2026
    assert "calc_icmsst.js" not in admin.get("/dp/calculos").get_data(as_text=True)
    with admin.session_transaction() as s:
        csrf = s["csrf"]

    def gravar(cliente, token, **dados):
        return cliente.post("/fiscal/mva/historico", data={"csrf": token, "dados": json.dumps(dados)})

    ok = gravar(admin, csrf, descricao="Produto A", item="1", mva_st="45", aliq_inter="4", aliq_interna="18")
    assert ok.status_code == 200 and ok.get_json()["itens"][0]["mva_ajustada"] == "69.7561"
    menor = gravar(admin, csrf, descricao="Produto B", mva_st="45", aliq_inter="18", aliq_interna="4")
    assert menor.status_code == 400 and "menor que a MVA original" in menor.get_json()["erros"][0]
    ruim = gravar(admin, csrf, descricao="Produto C", mva_st="45", aliq_inter="100", aliq_interna="18")
    assert ruim.status_code == 400 and ruim.get_json()["erros"] == ["Verificar alíquotas."]
    assert gravar(admin, csrf, descricao="", mva_st="45", aliq_inter="4", aliq_interna="18").status_code == 400
    lista = admin.get("/fiscal/mva/historico?busca=duto A").get_json()["itens"]
    assert len(lista) == 1 and lista[0]["criado_por"] and lista[0]["mva_st"] == "45.0000"
    assert admin.get("/fiscal/mva/historico?busca=inexistente").get_json()["itens"] == []
    # equipe do Fiscal compartilha; outro setor não acessa
    fis = colaborador_logado(app, admin, "Fabio Fiscal", "fabiof", "FISCAL")
    assert len(fis.get("/fiscal/mva/historico").get_json()["itens"]) == 1
    rui = colaborador_logado(app, admin, "Rui Pessoal", "ruip", "DP")
    with rui.session_transaction() as s:
        csrf_r = s["csrf"]
    assert rui.get("/fiscal/mva/historico").status_code == 403
    assert gravar(rui, csrf_r, descricao="X", mva_st="45", aliq_inter="4", aliq_interna="18").status_code == 403
    assert len(consulta(app, "SELECT id FROM historico_mva")) == 1


def test_cabecalho_de_impressao_com_logo_em_todos_os_setores(ctx):
    """01/12/2026: impressão/PDF de Cálculos com cabeçalho próprio (data + Cálculos + logo oficial) e sem o do navegador."""
    from pathlib import Path
    app, _ = ctx
    admin = admin_logado(app)
    for rota, setor in (("/contabil/calculos", "Contábil"), ("/fiscal/calculos", "Fiscal"), ("/dp/calculos", "Pessoal")):
        html = admin.get(rota).get_data(as_text=True)
        assert 'class="calc-cab-impressao"' in html and "sgcf_logo_impressao.png" in html and "calc_impressao.css" in html
        assert "data-impressao-data" in html and f"Cálculos · Dep. {setor}" in html
    css = (Path(__file__).resolve().parents[1] / "sistema_web" / "static" / "calc_impressao.css").read_text(encoding="utf-8")
    assert "@page { size: A4; margin: 0; }" in css and "box-decoration-break: clone" in css
    assert admin.get("/static/sgcf_logo_impressao.png").status_code == 200
    assert "calc_impressao.css" not in admin.get("/tarefas").get_data(as_text=True)   # só na tela Cálculos


def test_antecipacao_aba(ctx):
    """03/12/2026: aba Antecipação (Calculadora_Antecipacao_500_itens.xlsm no padrão de planilha), ao lado da ICMS-ST por NF."""
    import json
    app, _ = ctx
    admin = admin_logado(app)
    html = admin.get("/fiscal/calculos?aba=antec").get_data(as_text=True)
    assert 'data-calc="antec" hidden' not in html
    for trecho in ('id="calc-antec" data-calc="antec"', 'data-aba="antec" role="tab" aria-selected="true"', "Antecipação",
                   "antecipacao_regras.js", "calc_antecipacao.js", "calc_planilha.js", 'id="cp-modelo-aitens"', "data-interna",
                   'data-kpi="diferencial"', "Base recomposta", "Comparativo com o XML", "Conferência por NF"):
        assert trecho in html, trecho
    assert 'data-calc="stnf" hidden' in html
    # campos herdados da ICMS-ST que não entram em conta ficaram fora da aba (decisão do usuário)
    secao = html.split('id="calc-antec"')[1].split('id="calc-confronto"')[0]
    for fora in ('data-f="redSt"', 'data-f="aliqSt"', 'data-f="recolher"', 'data-f="fundamento"', 'data-f="mvaSt"'):
        assert fora not in secao, fora
    assert "calc_antecipacao.js" not in admin.get("/dp/calculos").get_data(as_text=True)
    # Excel pela rota genérica (tabelas já calculadas no navegador)
    with admin.session_transaction() as s:
        csrf = s["csrf"]
    dados = {"titulo": "Antecipação", "arquivo": "Antecipacao_NF_1001",
             "abas": [{"nome": "Resumo", "colunas": ["Indicador", "Valor (R$)"], "linhas": [["Total diferencial", "4,87"]]}]}
    r = admin.post("/fiscal/calculos/excel", data={"csrf": csrf, "dados": json.dumps(dados)})
    assert r.status_code == 200 and "spreadsheetml" in r.headers["Content-Type"]
    rui = colaborador_logado(app, admin, "Rui Pessoal", "ruip", "DP")
    assert rui.get("/fiscal/calculos?aba=antec").status_code == 403
