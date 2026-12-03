"""v2.1 - empresas do ERP, regime, carteira (responsável fixo por setor) e modelos de obrigação."""
import io
import pathlib
import sys

import openpyxl

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import carteira  # noqa: E402
from test_sistema_web import (acessos, admin_logado, colaborador_logado, consulta, csrf, ctx,  # noqa: E402,F401
                              entrar)



def test_obrigacoes_cadastro_validacao_e_planilha(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    tok = csrf(admin, "/obrigacoes?departamento=FISCAL")
    r = admin.post("/obrigacoes/salvar", data={"csrf": tok, "departamento": "FISCAL", "nome": "Lançamento de NF",
                                               "regimes": ["SIMPLES", "REAL"], "periodicidade": "MENSAL",
                                               "dia_prazo": "10", "meses_apos": "1", "dia_nao_util": "ANTECIPAR",
                                               "libera_setores": "1"})
    assert r.status_code == 302
    m = consulta(app, "SELECT * FROM modelos_obrigacao")[0]
    assert (m["regimes"], m["dia_prazo"], m["libera_setores"], m["aguarda_fiscal"]) == ("SIMPLES,REAL", 10, 1, 0)
    html = admin.get("/obrigacoes?departamento=FISCAL").get_data(as_text=True)
    assert "dia 10 do mês seguinte (antecipa se não for dia útil)" in html and "libera os outros setores" in html
    # validações: anual sem mês, nome repetido
    r = admin.post("/obrigacoes/salvar", data={"csrf": tok, "departamento": "FISCAL", "nome": "DEFIS",
                                               "periodicidade": "ANUAL"})
    assert "Mês da competência" in admin.get(r.headers["Location"]).get_data(as_text=True)
    r = admin.post("/obrigacoes/salvar", data={"csrf": tok, "departamento": "FISCAL", "nome": "Lançamento de NF",
                                               "periodicidade": "MENSAL"})
    assert "Já existe" in admin.get(r.headers["Location"]).get_data(as_text=True)
    # planilha: baixa, preenche e reimporta (atualiza a existente e inclui nova)
    r = admin.get("/obrigacoes/planilha.xlsx?departamento=FISCAL")
    wb = openpyxl.load_workbook(io.BytesIO(r.data))
    ws = wb["Obrigações"]
    assert ws["B2"].value == "Lançamento de NF" and ws["C2"].value == "SIMPLES,REAL" and "Como preencher" in wb.sheetnames
    ws["F2"] = 12
    ws.append(["CONTABIL", "Conciliação bancária", "TODOS", "MENSAL", None, 20, 1, "POSTERGAR", "Não", "Sim", "Sim"])
    buf = io.BytesIO()
    wb.save(buf)
    r = admin.post("/obrigacoes/importar", data={"csrf": tok, "planilha": (io.BytesIO(buf.getvalue()), "obr.xlsx")},
                   content_type="multipart/form-data")
    assert "1 novas, 1 atualizadas" in admin.get(r.headers["Location"]).get_data(as_text=True)
    lista = {m["nome"]: m for m in consulta(app, "SELECT * FROM modelos_obrigacao")}
    assert lista["Lançamento de NF"]["dia_prazo"] == 12
    assert lista["Conciliação bancária"]["aguarda_fiscal"] == 1 and lista["Conciliação bancária"]["regimes"] == ""
    # linha inválida aborta tudo
    ws.append(["FISCAL", "Errada", "XPTO", "MENSAL"])
    buf = io.BytesIO()
    wb.save(buf)
    r = admin.post("/obrigacoes/importar", data={"csrf": tok, "planilha": (io.BytesIO(buf.getvalue()), "obr.xlsx")},
                   content_type="multipart/form-data")
    assert "Regime inválido" in admin.get(r.headers["Location"]).get_data(as_text=True)
    assert consulta(app, "SELECT COUNT(*) n FROM modelos_obrigacao")[0]["n"] == 2
    tok2 = csrf(admin, "/obrigacoes")
    admin.post(f"/obrigacoes/{lista['Lançamento de NF']['id']}/alternar", data={"csrf": tok2})
    assert consulta(app, "SELECT ativo FROM modelos_obrigacao WHERE nome = 'Lançamento de NF'")[0]["ativo"] == 0
    eventos = [a["detalhe"] for a in acessos(app) if a["evento"] == "OBRIGACAO"]
    assert any(e.startswith("Criou a obrigação Lançamento de NF") for e in eventos)
    assert any(e.startswith("Importou planilha de obrigações") for e in eventos)
