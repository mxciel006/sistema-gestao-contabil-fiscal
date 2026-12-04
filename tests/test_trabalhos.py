"""Trabalhos pesados em processo separado e cookie da sessão (03/12/2026, ajustes do teste de carga).

Dados fictícios. Os testes com processo de verdade sobem 1 processo filho (alguns segundos no Windows)."""
import io
import json
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import calc_excel, trabalhos
from sistema_web.app import criar_app
from test_sistema_web import Relogio, admin_logado, ctx  # noqa: F401

TABELA = {"titulo": "Teste", "abas": [{"nome": "Itens", "colunas": ["A", "B"], "linhas": [[1, 2], [3, 4]]}]}


def _cai():   # nível de módulo: vai para o processo filho por pickle
    os._exit(3)


def _pid():
    return os.getpid()


def test_sem_processos_roda_aqui():
    t = trabalhos.Trabalhos(0)
    assert t.executar(_pid) == os.getpid()
    t.aquecer()   # sem pool: não faz nada
    t.desligar()


def test_processo_separado_resultado_e_erros_voltam():
    t = trabalhos.Trabalhos(1)
    try:
        assert t.executar(_pid) != os.getpid()
        assert t.executar(calc_excel.gerar, TABELA)[:2] == b"PK"
        with pytest.raises(calc_excel.ErroExportacao):   # exceção do filho chega igual na rota
            t.executar(calc_excel.gerar, {"abas": []})
    finally:
        t.desligar()


def test_filho_que_cai_nao_derruba_o_servidor():
    t = trabalhos.Trabalhos(1)
    try:
        t.executar(_pid)
        pool = t._pool
        with pytest.raises(BaseException):
            pool.submit(_cai).result()
        assert t.executar(_pid) == os.getpid()   # pool quebrado: roda no próprio processo, sem erro na tela
        assert t.executar(_pid) != os.getpid()   # e o seguinte já usa um processo novo
    finally:
        t.desligar()


@pytest.fixture()
def app_processo(tmp_path):
    app = criar_app(tmp_path / "dados", tmp_path / "base", relogio=Relogio(), resolver_maquina=False,
                    trabalhos_processos=1)
    app.config["TESTING"] = True
    yield app
    app.extensions["trabalhos"].desligar()
    app.extensions["execucoes"].desligar()


def _post(c, rota, **dados):
    with c.session_transaction() as s:
        token = s["csrf"]
    return c.post(rota, data=dict(dados, csrf=token), content_type="multipart/form-data")


def test_rotas_pesadas_pelo_processo_separado(app_processo):
    pytest.importorskip("brazilfiscalreport")
    from test_danfe_lote import nfe
    import test_confronto_nfe as tc
    admin = admin_logado(app_processo)
    r = _post(admin, "/fiscal/danfe/pdf", arquivos=[(io.BytesIO(nfe(1)), "a.xml")])
    assert r.status_code == 200 and r.data.startswith(b"%PDF") and r.headers["X-Danfe-Falhas"] == "0"
    conf = dict(cnpj=tc.CNPJ, competencia="2026-11", configs=json.dumps([tc.CONFIG, {"base": "escrita"}]))
    for rota, inicio in (("/fiscal/confronto/excel", b"PK"), ("/fiscal/confronto/word", b"PK")):
        r = _post(admin, rota, arquivos=[(io.BytesIO(tc.csv_bytes()), "b.csv"), (io.BytesIO(tc.sped()), "s.txt")],
                  **conf)
        assert r.status_code == 200 and r.data[:2] == inicio, rota
    r = _post(admin, "/fiscal/calculos/excel", dados=json.dumps(TABELA))
    assert r.status_code == 200 and r.data[:2] == b"PK"
    r = _post(admin, "/fiscal/calculos/excel", dados=json.dumps({"abas": []}))
    assert r.status_code == 400 and r.get_json()["erros"] == ["Nada para exportar."]


def test_um_lote_de_danfe_por_vez_mesmo_com_processo(app_processo):
    pytest.importorskip("brazilfiscalreport")
    from sistema_web import danfe_lote
    from test_danfe_lote import nfe
    admin = admin_logado(app_processo)
    assert danfe_lote._ocupado.acquire(blocking=False)
    try:
        r = _post(admin, "/fiscal/danfe/pdf", arquivos=[(io.BytesIO(nfe(1)), "a.xml")])
        assert r.status_code == 400 and "Outro lote" in r.get_json()["erros"][0]
    finally:
        danfe_lote._ocupado.release()


def test_consulta_automatica_nao_reenvia_o_cookie(ctx):
    """O cookie só vai quando a sessão muda: presença/chat não sobrescrevem o aviso de um POST simultâneo."""
    app, _ = ctx
    admin = admin_logado(app)
    assert admin.get("/").headers.getlist("Set-Cookie")             # tela comum renova "ultimo" (inatividade)
    assert not admin.get("/chat/api/novidades").headers.getlist("Set-Cookie")
    with admin.session_transaction() as s:
        token = s["csrf"]
    r = admin.post("/presenca", data={"csrf": token, "aba": "x", "marca": "1"})
    assert r.status_code == 200 and not r.headers.getlist("Set-Cookie")
