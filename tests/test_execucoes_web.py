"""Fase 2 do sistema web: envio, análise, fila, downloads, versões e trilha de auditoria.

A base de conhecimento é sempre copiada para uma pasta temporária: os testes nunca alteram a base real.
"""
import io
import json
import pathlib
import re
import shutil
import sys
import zipfile

import pytest

RAIZ = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ))
from sistema_web import db, execucoes  # noqa: E402
from sistema_web.app import criar_app  # noqa: E402

SENHA = "Sistema@2026"


def montar_app(tmp_path, copiar_base=True):
    base = tmp_path / "base"
    if copiar_base:
        shutil.copytree(RAIZ / "exemplos" / "base_demo", base)
    else:
        base.mkdir()
    app = criar_app(tmp_path / "dados", base, resolver_maquina=False, sincrono=True)
    app.config["TESTING"] = True
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/configurar").get_data(as_text=True)).group(1)
    c.post("/configurar", data={"csrf": tok, "nome": "Teste", "login": "admin", "senha": SENHA, "confirmacao": SENHA})
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").get_data(as_text=True)).group(1)
    assert c.post("/login", data={"csrf": tok, "usuario": "admin", "senha": SENHA}).status_code == 302
    return app, c


def token(c, url="/execucoes/nova"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


def enviar(c, arquivos):
    dados = {"csrf": token(c), "arquivos": [(open(p, "rb") if isinstance(p, pathlib.Path) else p[0], p.name
                                              if isinstance(p, pathlib.Path) else p[1]) for p in arquivos]}
    r = c.post("/execucoes/nova", data=dados, content_type="multipart/form-data")
    for item in dados["arquivos"]:
        item[0].close()
    return r


def gerar(c, eid, cnpj="12345678000195", comps=("09/2026",)):
    dados = {"csrf": token(c, f"/execucoes/{eid}"), "cnpj": cnpj, "competencias": list(comps)}
    for campo, _ in execucoes.OPCOES:
        dados[campo] = "1"
    return c.post(f"/execucoes/{eid}/gerar", data=dados)


def consulta(app, sql, *args):
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


# ---------------------------------------------------------------------------- sem rede
def test_nome_seguro():
    assert execucoes.nome_seguro("Lançamentos.xls") == "Lançamentos.xls"
    assert execucoes.nome_seguro(r"..\..\Windows\x.xls") == "x.xls"
    assert execucoes.nome_seguro("a:b?.xls") == "a_b_.xls"
    assert execucoes.nome_seguro("...") == "arquivo"


def test_dinheiro_sem_float():
    assert execucoes.dinheiro(234165.44) == "234165.44"
    assert execucoes.dinheiro(0.125) == "0.13"


def test_envio_recusa_extensao(tmp_path):
    app, c = montar_app(tmp_path, copiar_base=False)
    r = enviar(c, [(io.BytesIO(b"x"), "virus.exe")])
    assert "não aceito" in r.get_data(as_text=True)
    assert consulta(app, "SELECT * FROM execucoes") == []


def test_envio_vazio(tmp_path):
    app, c = montar_app(tmp_path, copiar_base=False)
    r = c.post("/execucoes/nova", data={"csrf": token(c)}, content_type="multipart/form-data")
    assert "Selecione os relatórios" in r.get_data(as_text=True)


def test_arquivo_nao_reconhecido_sem_empresa(tmp_path):
    app, c = montar_app(tmp_path, copiar_base=False)
    r = enviar(c, [(io.BytesIO(b"a;b\n1;2\n"), "qualquer.csv"), (io.BytesIO(b"a;b\n"), "qualquer.csv")])
    eid = int(r.headers["Location"].rsplit("/", 1)[1])
    nomes = [a["nome"] for a in consulta(app, "SELECT nome FROM execucao_arquivos WHERE execucao_id = ?", eid)]
    assert nomes == ["qualquer.csv", "qualquer (2).csv"]  # mesmo nome não sobrescreve
    html = c.get(f"/execucoes/{eid}").get_data(as_text=True)
    assert "Nenhum relatório do ERP com CNPJ" in html
    assert gerar(c, eid).status_code == 302
    assert consulta(app, "SELECT status FROM execucoes WHERE id = ?", eid)[0]["status"] == "ANALISADO"


def test_download_fora_da_pasta_bloqueado(tmp_path):
    app, c = montar_app(tmp_path, copiar_base=False)
    r = enviar(c, [(io.BytesIO(b"a;b\n"), "x.csv")])
    eid = int(r.headers["Location"].rsplit("/", 1)[1])
    execs = app.extensions["execucoes"]
    with pytest.raises(PermissionError):
        execs.caminho_arquivo(eid, "../../sistema.db")
    assert c.get(f"/execucoes/{eid}/arquivos/9999").status_code == 404
    assert c.get(f"/execucoes/{eid + 1}").status_code == 404


def test_interrompidas_viram_erro(tmp_path):
    app, c = montar_app(tmp_path, copiar_base=False)
    r = enviar(c, [(io.BytesIO(b"a;b\n"), "x.csv")])
    eid = int(r.headers["Location"].rsplit("/", 1)[1])
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE execucoes SET status = 'PROCESSANDO' WHERE id = ?", (eid,))
    con.close()
    assert app.extensions["execucoes"].recuperar_interrompidas() == 1
    assert consulta(app, "SELECT status FROM execucoes WHERE id = ?", eid)[0]["status"] == "ERRO"


def test_trilha_somente_inclusao(tmp_path):
    import sqlite3
    app, c = montar_app(tmp_path, copiar_base=False)
    enviar(c, [(io.BytesIO(b"a;b\n"), "x.csv")])
    con = db.conectar(app.config["CAMINHO_DB"])
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM eventos")
    con.close()


def test_paginas_abrem_sem_execucoes(tmp_path):
    _app, c = montar_app(tmp_path, copiar_base=False)
    for url in ("/", "/historico", "/execucoes/nova"):
        assert c.get(url).status_code == 200



