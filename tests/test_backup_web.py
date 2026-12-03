"""Fase 5: backup (sempre para pasta temporária, nunca no Z:), tutorial e página de ajuda."""
import datetime as dt
import pathlib
import re
import shutil

import pytest
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import backup  # noqa: E402
from sistema_web.app import criar_app  # noqa: E402

SENHA = "Sistema@2026"
RAIZ = pathlib.Path(__file__).resolve().parents[1]


class Relogio:
    def __init__(self):
        self.t = dt.datetime(2026, 11, 17, 9, 0, 0)

    def __call__(self):
        return self.t


def montar(tmp_path, destino):
    base = tmp_path / "base"
    shutil.copytree(RAIZ / "exemplos" / "base_demo", base)
    (base / "12345678000195" / "_backup").mkdir(exist_ok=True)
    (base / "12345678000195" / "_backup" / "velho.csv").write_text("x", encoding="utf-8")
    rel = Relogio()
    app = criar_app(tmp_path / "dados", base, relogio=rel, resolver_maquina=False, sincrono=True,
                    destino_backup=destino)
    app.config["TESTING"] = True
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/configurar").get_data(as_text=True)).group(1)
    c.post("/configurar", data={"csrf": tok, "nome": "Teste", "login": "admin", "senha": SENHA, "confirmacao": SENHA})
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").get_data(as_text=True)).group(1)
    c.post("/login", data={"csrf": tok, "usuario": "admin", "senha": SENHA})
    return app, c, rel


def test_backup_completo(tmp_path):
    destino = tmp_path / "Z_backup"
    app, c, rel = montar(tmp_path, destino)
    execs = app.config["PASTA_DADOS"] / "execucoes" / "000001" / "entrada"
    execs.mkdir(parents=True)
    (execs / "Lançamentos.xls").write_bytes(b"abc")
    bkp = app.extensions["backup"]
    assert bkp.precisa()
    ok, msg = bkp.executar("Teste")
    assert ok, msg
    pasta = destino / "20261117_090000"
    con = sqlite3.connect(pasta / "sistema.db")  # cópia consistente e utilizável
    assert con.execute("SELECT COUNT(*) FROM acessos").fetchone()[0] >= 2
    con.close()
    assert (pasta / "base" / "12345678000195" / "depara_fornecedores_manual.csv").exists()
    assert not (pasta / "base" / "12345678000195" / "_backup").exists()
    assert (destino / "execucoes" / "000001" / "entrada" / "Lançamentos.xls").read_bytes() == b"abc"
    assert not bkp.precisa()
    html = c.get("/configuracoes").get_data(as_text=True)
    assert "17/11/2026 09:00:00" in html and "Fazer backup agora" in html and "falhou" not in html
    rel.t += dt.timedelta(hours=25)
    assert bkp.precisa()
    # segundo backup: execuções só copia o que é novo
    ok, msg = bkp.executar("Teste")
    assert ok and "0 arquivo(s) novo(s)" in msg
    assert (destino / "20261118_100000" / "sistema.db").exists()


def test_mantem_30(tmp_path):
    destino = tmp_path / "Z_backup"
    app, _c, rel = montar(tmp_path, destino)
    bkp = app.extensions["backup"]
    for i in range(32):
        rel.t = dt.datetime(2026, 11, 1, 8, 0, 0) + dt.timedelta(hours=i)
        assert bkp.executar()[0]
    pastas = sorted(d.name for d in destino.iterdir() if d.name != "execucoes")
    assert len(pastas) == backup.MANTER and pastas[0] == "20261101_100000"


def test_falha_aparece_no_painel(tmp_path):
    destino = tmp_path / "arquivo_no_lugar_da_pasta"
    destino.write_text("x", encoding="utf-8")  # mkdir dentro de um arquivo falha (como Z: fora do ar)
    app, c, _ = montar(tmp_path, destino)
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/").get_data(as_text=True)).group(1)
    r = c.post("/backup", data={"csrf": tok})
    html = c.get(r.headers["Location"]).get_data(as_text=True)
    assert "Último backup falhou" in html
    assert "Último backup falhou" in c.get("/").get_data(as_text=True)  # alerta também na Visão Geral
    eventos = sqlite3.connect(app.config["CAMINHO_DB"]).execute("SELECT acao FROM eventos").fetchall()
    assert ("BACKUP_ERRO",) in eventos


def test_backup_desativado(tmp_path):
    app, c, _ = montar(tmp_path, None)
    assert app.extensions["backup"].executar()[0] is False
    assert "Desativado" in c.get("/configuracoes").get_data(as_text=True)


def test_ajuda_e_tutorial_pdf(tmp_path):
    _app, c, _ = montar(tmp_path, None)
    html = c.get("/ajuda").get_data(as_text=True)
    assert "Rotina do mês" in html and "Redefinir_Senha.bat" in html and "export do ERP" not in html
    r = c.get("/ajuda/pdf")
    assert r.mimetype == "application/pdf" and r.data.startswith(b"%PDF")
