"""Distribuição de lucros com exportação para o ERP (26/11/2026): sócios por empresa, contas, plano de contas,
lanctos.txt (formato da planilha de importação), CSV de rendimentos isentos da Reinf, histórico e permissões."""
import io
import json
import pathlib
import sys

import openpyxl

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import db, lucros  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx, na_carteira  # noqa: E402,F401

EMP = "11222333000181"
CPF_A, CPF_B, CNPJ_C = "52998224725", "11144477735", "11444777000161"


def base(app):
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("INSERT INTO empresas (cnpj, nome, ativa, apelido, regime, setor_fiscal, setor_contabil, setor_dp, codigo) "
                "VALUES (?, 'EMPRESA LUCRO LTDA', 1, 'LUCRO', 'PRESUMIDO', 1, 1, 1, '321')", (EMP,))
    con.close()


def distribuicao_exemplo():
    return {"empresa": EMP, "empresa_nome": "LUCRO", "competencia": "2026-10", "data_pagamento": "2026-11-10",
            "total": 1000001, "historico": "321", "conta_lucros_acumulados": "1700", "conta_irrf": "650",
            "socios": [
                {"id": 1, "nome": "ANA; SOCIA", "documento": CPF_A, "tipo": "PF", "participacao": 60.0, "valor": 600001,
                 "irrf": 0, "conta_lucros_pagar": "900", "conta_banco": "552"},
                {"id": 2, "nome": "BRUNO SOCIO", "documento": CPF_B, "tipo": "PF", "participacao": 40.0, "valor": 400000,
                 "irrf": 10000, "conta_lucros_pagar": "900", "conta_banco": "552"}]}


def test_arquivos_no_formato_do_erp():
    d = distribuicao_exemplo()
    txt = lucros.gerar_lanctos(d).decode("cp1252").split("\r\n")
    assert txt[0] == "31/10/2026;1700;;10000,01;321;PROVISAO DE LUCROS A DISTRIBUIR 10/2026;1;;;"
    assert txt[1] == "31/10/2026;;900;6000,01;321;PROVISAO DE LUCROS A DISTRIBUIR 10/2026 - ANA, SOCIA;;;;"   # ; removido
    assert txt[3] == "10/11/2026;900;;6000,01;321;PAGTO DE LUCROS DISTRIBUIDOS 10/2026 - ANA, SOCIA;1;;;"
    assert "10/11/2026;;552;3900,00;321;" in txt[6] and txt[7].startswith("10/11/2026;;650;100,00;321;IRRF")
    assert txt[-1] == "" and all(len(l.split(";")) == 10 for l in txt[:-1])
    csv, fora = lucros.gerar_reinf(d)
    linhas = csv.decode("cp1252").strip().split("\r\n")
    assert linhas == ["01/01/2027;" + CPF_A + ";BRASIL;12001;6000,01;10/11/2026" + ";" * 12]   # Bruno tem IRRF: fora
    assert [s["nome"] for s in fora] == ["BRUNO SOCIO"]


def planilha_balancete():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["BALANCETE"])
    ws.append(["Empresa: EMPRESA LUCRO LTDA"])
    ws.append(["Código", "Classificação", "Descrição da conta"])
    for cod, cl, ds in [(1, "1", "ATIVO"), (552, "1.1.1.02.01", "BANCO"), (1700, "2.3.5.01", "LUCROS ACUMULADOS"),
                        (900, "2.1.9.01", "LUCROS A PAGAR"), (650, "2.1.4.01", "IRRF A RECOLHER"), (60, "2.3.5", "RESERVAS")]:
        ws.append([cod, cl, ds])
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_fluxo_web(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    base(app)
    tok = csrf(admin, f"/empresas/{EMP}")
    # sócios: CPF inválido recusado; PF e PJ aceitos
    r = admin.post(f"/empresas/{EMP}/socios", data={"csrf": tok, "nome": "Erro", "documento": "12345678900",
                                                     "participacao": "10"})
    assert "dígito verificador" in admin.get(r.headers["Location"]).get_data(as_text=True)
    for nome, doc, pct in [("Ana Sócia", CPF_A, "60"), ("Bruno Sócio", CPF_B, "30"), ("Holding SA", CNPJ_C, "10")]:
        admin.post(f"/empresas/{EMP}/socios", data={"csrf": tok, "nome": nome, "documento": doc, "participacao": pct})
    socios = consulta(app, "SELECT * FROM socios WHERE empresa = ? ORDER BY id", EMP)
    assert [s["tipo"] for s in socios] == ["PF", "PF", "PJ"]
    html = admin.get(f"/empresas/{EMP}").get_data(as_text=True)
    assert "somam <span class=\"\">100.00%" in html and "Holding SA" in html
    # plano de contas: carrega do balancete e valida conta sintética
    r = admin.post(f"/empresas/{EMP}/plano", data={"csrf": tok, "balancete": (io.BytesIO(planilha_balancete()), "bal.xlsx")},
                   content_type="multipart/form-data")
    assert "Plano de contas carregado: 6 contas" in admin.get(r.headers["Location"]).get_data(as_text=True)
    r = admin.post(f"/empresas/{EMP}/lucros-contas", data={"csrf": tok, "conta_lucros_acumulados": "60"})
    assert "sintética" in admin.get(r.headers["Location"]).get_data(as_text=True)
    admin.post(f"/empresas/{EMP}/lucros-contas", data={"csrf": tok, "conta_lucros_acumulados": "1700",
                                                       "conta_lucros_pagar": "900", "conta_banco": "552",
                                                       "conta_irrf": "650", "historico": "321"})
    dados = admin.get(f"/contabil/lucros/dados?empresa={EMP}").get_json()
    assert dados["soma_participacoes"] == 100 and dados["socios"][0]["conta_banco"] == "552"
    # exportação
    pay = {"empresa": EMP, "competencia": "2026-10", "data_pagamento": "2026-11-10", "total": 1000000,
           "conta_lucros_acumulados": "1700", "conta_irrf": "650", "historico": "321",
           "socios": [{"id": s["id"], "valor": v, "irrf": 0, "conta_lucros_pagar": "900", "conta_banco": "552"}
                      for s, v in zip(socios, (600000, 300000, 100000))]}
    tok = csrf(admin, "/contabil/calculos?aba=lucros")
    ruim = dict(pay, total=999999)
    assert "diferente do lucro" in " ".join(admin.post("/contabil/lucros/exportar", data={
        "csrf": tok, "dados": json.dumps(ruim)}).get_json()["erros"])
    ruim = dict(pay, socios=[dict(pay["socios"][0], conta_banco="9999")] + pay["socios"][1:])
    assert "não existe no plano" in " ".join(admin.post("/contabil/lucros/exportar", data={
        "csrf": tok, "dados": json.dumps(ruim)}).get_json()["erros"])
    j = admin.post("/contabil/lucros/exportar", data={"csrf": tok, "dados": json.dumps(pay)}).get_json()
    pagina = admin.get(j["url"]).get_data(as_text=True)
    assert "Baixar lanctos.txt" in pagina and "Baixar CSV da Reinf" in pagina and "LUCROS A PAGAR" in pagina
    did = j["url"].rsplit("/", 1)[1]
    txt = admin.get(f"/contabil/lucros/{did}/lanctos.txt").data.decode("cp1252")
    assert txt.startswith("31/10/2026;1700;;10000,00;321;") and txt.count("\r\n") == 1 + 3 + 3 + 3
    csv = admin.get(f"/contabil/lucros/{did}/reinf.csv").data.decode("cp1252")
    assert csv.count("12001") == 3 and CNPJ_C in csv
    # reexportar a mesma competência pede confirmação
    j = admin.post("/contabil/lucros/exportar", data={"csrf": tok, "dados": json.dumps(pay)}).get_json()
    assert "já foi exportada" in j["confirmar"]
    j = admin.post("/contabil/lucros/exportar", data={"csrf": tok, "dados": json.dumps(dict(pay, reexportar=True))}).get_json()
    assert j["url"]
    assert consulta(app, "SELECT COUNT(*) n FROM distribuicoes_lucros")[0]["n"] == 2
    # permissões: Contábil pode, Fiscal não
    rob = colaborador_logado(app, admin, "Roberto Dias", "roberto", "CONTABIL")
    # carteira (02/12/2026): colaborador só vê as empresas que estão com ele
    assert rob.get(f"/contabil/lucros/{did}").status_code == 403
    assert rob.get(f"/contabil/lucros/dados?empresa={EMP}").status_code == 403
    assert EMP not in rob.get("/contabil/calculos?aba=lucros").get_data(as_text=True)
    na_carteira(app, "roberto", EMP)
    assert rob.get(f"/contabil/lucros/{did}").status_code == 200
    assert rob.get(f"/contabil/lucros/dados?empresa={EMP}").status_code == 200
    assert EMP in rob.get("/contabil/calculos?aba=lucros").get_data(as_text=True)
    fis = colaborador_logado(app, admin, "Fabio Fiscal", "fabio", "FISCAL")
    assert fis.get(f"/contabil/lucros/dados?empresa={EMP}").status_code == 403
    assert fis.get(f"/contabil/lucros/{did}/lanctos.txt").status_code == 403
    tok = csrf(fis, "/tarefas")
    assert fis.post("/contabil/lucros/exportar", data={"csrf": tok, "dados": json.dumps(pay)}).status_code == 403
