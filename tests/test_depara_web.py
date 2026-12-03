"""Fase 4: edição do De-Para manual pela tela (sempre numa CÓPIA da base real)."""
import pathlib
import re
import sqlite3
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from despesas_auto import util  # noqa: E402
from despesas_auto.base_conhecimento import BaseConhecimento  # noqa: E402
from despesas_auto.seguranca import trava_base  # noqa: E402
from sistema_web import db, depara  # noqa: E402
from test_execucoes_web import consulta, montar_app  # noqa: E402

CNPJ = "12345678000195"
NOVO = "11222333000181"  # CNPJ com dígitos verificadores válidos, fora da base


@pytest.fixture
def ctx(tmp_path):
    app, c = montar_app(tmp_path)
    base = app.config["PASTA_BASE"]
    plano = depara.Plano(base, CNPJ)
    analitica = next(cod for cod, (_, _, an) in plano.contas.items() if an)
    sintetica = next((cod for cod, (_, _, an) in plano.contas.items() if not an), None)
    return app, c, base, analitica, sintetica


def pagina(c, **params):
    q = "&".join(f"{k}={v}" for k, v in params.items())
    return c.get(f"/depara?{q}").get_data(as_text=True)


def form(c, tabela="fornecedores", **campos):
    html = pagina(c, cnpj=CNPJ, tabela=tabela)
    dados = {"csrf": re.search(r'name="csrf" value="([^"]+)"', html).group(1),
             "sha": re.search(r'name="sha" value="([^"]*)"', html).group(1), "cnpj": CNPJ, "tabela": tabela}
    dados.update(campos)
    r = c.post("/depara", data=dados)
    assert r.status_code == 302
    return c.get(r.headers["Location"]).get_data(as_text=True)


def test_lista_tabelas_da_base(ctx):
    _app, c, *_ = ctx
    html = pagina(c, cnpj=CNPJ, tabela="fornecedores")
    assert "CHAVEIRO EXEMPLO" in html and "2233" in html and "Fornecedor → conta CRÉDITO (2)" in html
    html = pagina(c, cnpj=CNPJ, tabela="naturezas")
    assert "04.05.03 - Aluguel" in html and "Natureza → conta DÉBITO (4)" in html


def test_validacoes(ctx):
    app, c, base, analitica, sintetica = ctx
    antes = (base / CNPJ / "depara_fornecedores_manual.csv").read_bytes()
    assert "CNPJ/CPF inválido" in form(c, acao="INCLUIR", documento="123", conta=str(analitica))
    assert "dígito verificador" in form(c, acao="INCLUIR", documento="11.222.333/0001-82", conta=str(analitica))
    assert "não existe no plano" in form(c, acao="INCLUIR", documento=NOVO, conta="99999999")
    if sintetica:
        assert "sintética" in form(c, acao="INCLUIR", documento=NOVO, conta=str(sintetica))
    html = form(c, acao="INCLUIR", documento="11.444.777/0001-61", conta=str(analitica))
    assert "Já existe uma linha" in html
    assert 'value="11.444.777/0001-61"' in html  # o que foi digitado volta para a tela
    assert (base / CNPJ / "depara_fornecedores_manual.csv").read_bytes() == antes
    assert consulta(app, "SELECT * FROM depara_alteracoes") == []


def test_incluir_alterar_excluir_com_historico(ctx):
    app, c, base, analitica, _ = ctx
    arq = base / CNPJ / "depara_fornecedores_manual.csv"
    html = form(c, acao="INCLUIR", documento="11.222.333/0001-81", nome="NOVO FORNECEDOR", conta=str(analitica),
                observacao="teste")
    assert "Linha incluída" in html
    linhas, _ = util.ler_csv(arq)
    assert linhas[1][0].startswith("# exemplo")                       # comentário preservado
    assert [NOVO, "NOVO FORNECEDOR", str(analitica), "teste"] in linhas  # CNPJ gravado só com dígitos (texto)
    # o motor lê a nova regra com prioridade máxima
    b = BaseConhecimento(base, CNPJ).carregar()
    assert b.forn_manual[NOVO][0] == analitica
    assert list((base / CNPJ / "_backup").glob("depara_fornecedores_manual_*.csv"))
    # alterar (linha 3 = a nova)
    outra = next(cod for cod, (_, _, an) in depara.Plano(base, CNPJ).contas.items() if an and cod != analitica)
    html = form(c, acao="ALTERAR", indice="2", documento=NOVO, nome="NOVO FORNECEDOR", conta=str(outra), observacao="x")
    assert "Linha alterada" in html
    # excluir
    html = form(c, acao="EXCLUIR", indice="2")
    assert "Linha excluída" in html and "NOVO FORNECEDOR" not in html.split("Histórico de alterações")[0]
    hist = consulta(app, "SELECT acao, antes, depois, sha_antes, sha_depois FROM depara_alteracoes ORDER BY id")
    assert [h["acao"] for h in hist] == ["INCLUIR", "ALTERAR", "EXCLUIR"]
    assert hist[1]["antes"] and str(analitica) in hist[1]["antes"] and str(outra) in hist[1]["depois"]
    assert hist[2]["depois"] is None and hist[0]["sha_depois"] == hist[1]["sha_antes"]
    con = db.conectar(app.config["CAMINHO_DB"])
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM depara_alteracoes")
    con.close()


def test_natureza_qualquer_fornecedor(ctx):
    _app, c, base, analitica, _ = ctx
    html = form(c, "naturezas", acao="INCLUIR", natureza="04.09.99 - Teste", conta=str(analitica))
    assert "Linha incluída" in html
    b = BaseConhecimento(base, CNPJ).carregar()
    assert b.nat_manual[("04.09.99", "*")] == analitica
    assert "Já existe" in form(c, "naturezas", acao="INCLUIR", natureza="04.09.99 - outro texto", conta=str(analitica))


def test_tabela_mudou_desde_que_a_tela_abriu(ctx):
    _app, c, base, analitica, _ = ctx
    html = pagina(c, cnpj=CNPJ, tabela="fornecedores")
    tok = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    sha = re.search(r'name="sha" value="([^"]*)"', html).group(1)
    arq = base / CNPJ / "depara_fornecedores_manual.csv"
    arq.write_bytes(arq.read_bytes() + "99887766000155;EDITADO NO EXCEL;1;\r\n".encode())
    r = c.post("/depara", data={"csrf": tok, "sha": sha, "cnpj": CNPJ, "tabela": "fornecedores", "acao": "INCLUIR",
                                "documento": NOVO, "conta": str(analitica)})
    assert "alterada por outra pessoa" in c.get(r.headers["Location"]).get_data(as_text=True)
    assert NOVO not in arq.read_text(encoding="utf-8-sig")


def test_nao_grava_durante_execucao(ctx):
    _app, c, base, analitica, _ = ctx
    with trava_base(base / CNPJ):
        html = form(c, acao="INCLUIR", documento=NOVO, conta=str(analitica))
    assert "Uma execução está usando a base" in html


def test_empresa_desconhecida(ctx):
    _app, c, *_ = ctx
    assert c.get("/depara?cnpj=99999999000199").status_code == 404
