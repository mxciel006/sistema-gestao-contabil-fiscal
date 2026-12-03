"""Gorro de Papai Noel na tela de login (30/11/2026): só de 30/11 a 25/12 de todo ano, pela data do servidor."""
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from test_sistema_web import admin_logado, ctx  # noqa: E402,F401


def test_gorro_so_no_periodo_e_so_no_login(ctx):
    app, rel = ctx
    admin_logado(app)
    visitante = app.test_client()
    casos = {dt.datetime(2026, 11, 29, 23, 59): False, dt.datetime(2026, 11, 30, 0, 0): True,
             dt.datetime(2026, 12, 25, 23, 59): True, dt.datetime(2026, 12, 26, 0, 0): False,
             dt.datetime(2027, 7, 10, 12, 0): False, dt.datetime(2027, 12, 1, 8, 0): True}
    for quando, esperado in casos.items():
        rel.t = quando
        html = visitante.get("/login").get_data(as_text=True)
        assert ("gorro-natal" in html) is esperado, quando
    rel.t = dt.datetime(2026, 12, 10, 9, 0)
    html = visitante.get("/login").get_data(as_text=True)
    assert 'aria-hidden="true"' in html.split("gorro-natal")[1][:60]                 # decorativo
    assert "gorro-natal" not in app.test_client().get("/nao-existe").get_data(as_text=True)   # só no login
