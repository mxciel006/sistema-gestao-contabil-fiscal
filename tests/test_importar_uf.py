"""Importação de UF e município pela tela de Empresas (relatório 'Empresas' / dados cadastrais do ERP)."""
import io
import pathlib
import sys

import openpyxl

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import db  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401


def _relatorio(fichas):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Empresa:", "SISTEMA (fictício)", "Página:", "1/1"])
    ws.append(["EMPRESAS"])
    for cod, doc, mun, uf in fichas:
        ws.append(["Código:", str(cod), "Data da inscrição:"])
        ws.append(["Município:", mun, "Duração do contrato:", "Indeterminado"])
        ws.append(["UF:", uf, "Data:"])
        ws.append(["CNPJ/CPF/CEI/CAEPF:", doc, "Data de registro:"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_importa_uf_municipio_e_sugere_caracteristicas(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("INSERT INTO empresas (cnpj, nome, ativa, regime, ie, setor_fiscal, setor_contabil, setor_dp) "
                "VALUES ('11111111000111', 'ALFA', 1, 'REAL', '0012345678901', 1, 1, 1)")
    con.execute("INSERT INTO empresas (cnpj, nome, ativa, regime, setor_fiscal, setor_contabil, setor_dp) "
                "VALUES ('22222222000122', 'BETA', 1, 'SIMPLES', 1, 1, 1)")
    con.close()
    arq = _relatorio([(1, "11.111.111/0001-11", "POUSO ALEGRE", "MG"), (2, "22.222.222/0001-22", "SAO PAULO", "SP")])
    tok = csrf(admin, "/empresas")
    r = admin.post("/empresas/importar", content_type="multipart/form-data",
                   data={"csrf": tok, "dados": (io.BytesIO(arq), "Empresas.xlsx")})
    html = admin.get(r.headers["Location"]).get_data(as_text=True)
    assert "UF e município atualizados" in html
    e = {x["cnpj"]: x for x in consulta(app, "SELECT cnpj, uf, municipio, caracteristicas FROM empresas")}
    assert (e["11111111000111"]["uf"], e["11111111000111"]["municipio"]) == ("MG", "POUSO ALEGRE")
    assert e["11111111000111"]["caracteristicas"] == "ICMS,EFD_ICMS_IPI"                 # IE + Real
    assert (e["22222222000122"]["uf"], e["22222222000122"]["caracteristicas"]) == ("SP", "")   # sem IE
    # arquivo errado: mensagem clara
    r = admin.post("/empresas/importar", content_type="multipart/form-data",
                   data={"csrf": tok, "dados": (io.BytesIO(b"nao e planilha"), "Empresas.xls")})
    assert "Não consegui ler o relatório de dados cadastrais" in admin.get(r.headers["Location"]).get_data(as_text=True)
    # sem nenhum arquivo
    r = admin.post("/empresas/importar", data={"csrf": tok})
    assert "Envie pelo menos um" in admin.get(r.headers["Location"]).get_data(as_text=True)
    # só o Admin importa
    rui = colaborador_logado(app, admin, "Rui Fiscal", "ruif", "FISCAL")
    assert rui.post("/empresas/importar", data={"csrf": csrf(rui, "/tarefas")}).status_code == 403
