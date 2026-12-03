"""Presença Online/Offline (25/11/2026): sinal de vida por aba, limite de 150 s, aviso ao fechar, várias abas,
"visto por último" só para o Admin e sessão que continua expirando por inatividade."""
import datetime as dt
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import presenca  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401

T0 = dt.datetime(2026, 11, 25, 9, 0, 0)


def test_memoria_abas_limite_e_aviso_atrasado():
    p = presenca.Presenca()
    p.sinal(1, "a", 100, T0)
    p.sinal(1, "b", 100, T0)
    p.saiu(1, "a", 101, T0)                                            # fechou uma das abas
    assert p.online(T0) == {1}
    p.saiu(1, "b", 50, T0)                                             # aviso atrasado (marca antiga): ignorado
    assert p.online(T0 + dt.timedelta(seconds=149)) == {1}
    assert p.online(T0 + dt.timedelta(seconds=151)) == set()          # fechamento brusco: cai pelo limite
    p.sinal(2, "x", 1, T0)
    p.sair_de_tudo(2, T0)
    assert p.online(T0) == set() and p.visto(2) == T0
    assert presenca.ha_quanto(T0 - dt.timedelta(minutes=12), T0) == "há 12 min"
    assert presenca.ha_quanto(None, T0) == "nunca acessou"
    assert presenca.ha_quanto(T0 - dt.timedelta(hours=26), T0) == "há 1 dia"


def sinal(c, aba="aba1", saindo=False, marca=1, tok=None):
    tok = tok or csrf(c, "/tarefas")      # abrir /tarefas conta como atividade; no teste da sessão o token é reaproveitado
    dados = {"csrf": tok, "aba": aba, "marca": str(marca)}
    if saindo:
        dados["saindo"] = "1"
    return c.post("/presenca", data=dados)


def test_presenca_web(ctx):
    app, rel = ctx
    admin = admin_logado(app)
    ana = colaborador_logado(app, admin, "Ana Fiscal", "anaf", "FISCAL")
    bia = colaborador_logado(app, admin, "Bia Pessoal", "biap", "DP")
    ids = {r["login"]: r["id"] for r in consulta(app, "SELECT id, login FROM usuarios")}
    r = sinal(ana).get_json()
    assert r["online"] == [ids["anaf"]] and "visto" not in r              # colaborador: só o próprio status
    sinal(bia, saindo=False)
    sinal(bia, saindo=True, marca=2)                                       # Bia fechou a única aba
    r = sinal(admin).get_json()
    assert ids["anaf"] in r["online"] and ids["biap"] not in r["online"]
    assert r["visto"][str(ids["anaf"])] == "online agora" and r["visto"][str(ids["biap"])] == "há menos de 1 min"
    # quadro Equipe só para o Admin (30/11/2026): colaborador não vê nem recebe a lista
    html = ana.get("/departamento/FISCAL").get_data(as_text=True)
    assert "quadro-equipe" not in html and "Bia Pessoal" not in html and 'data-presenca-total' not in html
    html = admin.get("/departamento/FISCAL").get_data(as_text=True)
    assert "quadro-equipe" in html and "Bia Pessoal" in html and "data-visto" in html
    # Visão Geral do Admin: "visto por último"
    rel.avancar(minutes=12)
    html = admin.get("/").get_data(as_text=True)
    assert "há 12 min" in html and 'class="pres pres-off" data-presenca="%d"' % ids["biap"] in html
    # Ana parou de mandar sinal há 12 min: offline
    assert 'class="pres pres-off" data-presenca="%d"' % ids["anaf"] in html
    assert consulta(app, "SELECT visto_em FROM usuarios WHERE id = ?", ids["biap"])[0]["visto_em"]
    # o sinal não renova a sessão: só sinais por mais de 60 min -> sessão expira
    tok = csrf(ana, "/tarefas")
    for _ in range(6):                                                 # 54 min só de sinais
        rel.avancar(minutes=9)
        assert sinal(ana, tok=tok).status_code == 200
    rel.avancar(minutes=9)                                             # 63 min sem clique
    r = sinal(ana, tok=tok)
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert ids["anaf"] not in app.extensions["presenca"].online(rel())          # sessão encerrada = offline
    # sem login: não responde
    assert app.test_client().post("/presenca", data={"aba": "x"}).status_code in (302, 400)
    # nada disso vai para o log de acessos
    assert not consulta(app, "SELECT 1 FROM acessos WHERE detalhe LIKE '%presenca%'")
