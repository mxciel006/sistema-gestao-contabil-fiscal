"""Comprovantes nas etapas (30/11/2026): opcionais, tipos aceitos, 1 mês de guarda, permissões. Dados fictícios."""
import datetime as dt
import io
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import comprovantes, db, fiscal_carga  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401
from test_perfil_fiscal import _etapas, _fechamento_de, _preparar  # noqa: E402

PDF = b"%PDF-1.4 recibo de teste"


def _fechamento(app):
    _preparar(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE modelos_obrigacao SET ativo = 1 WHERE departamento = 'FISCAL'")
    fiscal_carga.converter_fechamento(con, "teste", dt.date(2026, 12, 5))
    t = _fechamento_de(con, "11111111000111")
    e = _etapas(con, t["id"])[0]
    con.close()
    return t, e


def test_anexar_baixar_remover_e_permissoes(ctx):
    app, _ = ctx
    pasta = pathlib.Path(app.config["CAMINHO_DB"]).parent
    admin = admin_logado(app)
    t, e = _fechamento(app)
    tok = csrf(admin, f"/tarefas/{t['id']}")
    html = admin.get(f"/tarefas/{t['id']}").get_data(as_text=True)
    assert "Anexar comprovante" in html and f'id="etapa-{e["id"]}"' in html
    r = admin.post(f"/tarefas/{t['id']}/comprovantes", content_type="multipart/form-data",
                   data={"csrf": tok, "etapa_id": str(e["id"]), "arquivos": (io.BytesIO(PDF), "recibo ICMS.pdf")})
    assert r.status_code == 302 and f"#etapa-{e['id']}" in r.headers["Location"]
    c = consulta(app, "SELECT * FROM comprovantes")[0]
    assert (c["etapa_id"], c["nome"]) == (e["id"], "recibo ICMS.pdf") and c["enviado_por"]
    assert c["expira_em"][:10] == (dt.date.fromisoformat(c["enviado_em"][:10]) + dt.timedelta(days=31)).isoformat()
    # mesmo arquivo de novo: ignorado; tipo não aceito: recusado
    admin.post(f"/tarefas/{t['id']}/comprovantes", content_type="multipart/form-data",
               data={"csrf": tok, "etapa_id": str(e["id"]), "arquivos": (io.BytesIO(PDF), "recibo ICMS.pdf")})
    r = admin.post(f"/tarefas/{t['id']}/comprovantes", content_type="multipart/form-data",
                   data={"csrf": tok, "etapa_id": str(e["id"]), "arquivos": (io.BytesIO(b"MZ"), "virus.exe")})
    assert "tipo não aceito" in admin.get(r.headers["Location"]).get_data(as_text=True)
    assert consulta(app, "SELECT COUNT(*) n FROM comprovantes")[0]["n"] == 1
    html = admin.get(f"/tarefas/{t['id']}").get_data(as_text=True)
    assert "recibo ICMS.pdf" in html and "Anexou comprovante" in html
    assert admin.get(f"/comprovantes/{c['id']}").data == PDF
    # colaborador de outro setor não vê; colaborador do Fiscal sem a empresa na carteira também não
    rob = colaborador_logado(app, admin, "Roberto Dias", "roberto", "CONTABIL", nova="SenhaDoRob#1")
    assert rob.get(f"/comprovantes/{c['id']}").status_code == 403
    rui = colaborador_logado(app, admin, "Rui Fiscal", "ruif", "FISCAL")
    assert rui.get(f"/comprovantes/{c['id']}").status_code == 403
    tok_r = csrf(rui, "/tarefas")
    assert rui.post(f"/tarefas/{t['id']}/comprovantes", content_type="multipart/form-data",
                    data={"csrf": tok_r, "arquivos": (io.BytesIO(PDF), "x.pdf")}).status_code == 403
    # remoção: arquivo apagado, registro fica
    admin.post(f"/comprovantes/{c['id']}/remover", data={"csrf": tok})
    c2 = consulta(app, "SELECT * FROM comprovantes WHERE id = ?", c["id"])[0]
    assert c2["removido_em"] and not (pasta / "comprovantes" / c["caminho"]).exists()
    assert admin.get(f"/comprovantes/{c['id']}").status_code == 404


def test_expira_em_um_mes(ctx):
    app, _ = ctx
    admin_logado(app)
    t, e = _fechamento(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    base = pathlib.Path(app.config["CAMINHO_DB"]).parent / "comprovantes"
    agora = dt.datetime(2026, 12, 1, 10, 0)
    assert comprovantes.enviar(con, base, t["id"], e["id"], [("guia.pdf", PDF)], "Ana", agora) == 1
    c = con.execute("SELECT * FROM comprovantes").fetchone()
    assert comprovantes.expurgar(con, base, agora + dt.timedelta(days=30)) == 0
    assert comprovantes.expurgar(con, base, agora + dt.timedelta(days=32)) == 1
    c = con.execute("SELECT * FROM comprovantes").fetchone()
    assert c["expirado_em"] and not (base / c["caminho"]).exists() and comprovantes.caminho(base, c) is None
    con.close()


def test_aviso_no_sino_perto_de_expirar(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    t, e = _fechamento(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    base = pathlib.Path(app.config["CAMINHO_DB"]).parent / "comprovantes"
    from sistema_web import tarefas
    enviado = dt.datetime(2026, 11, 1, 10, 0)
    comprovantes.enviar(con, base, t["id"], e["id"], [("guia.pdf", PDF)], "Admin Teste", enviado)
    adm = con.execute("SELECT * FROM usuarios WHERE perfil = 'ADMIN' LIMIT 1").fetchone()
    con.execute("UPDATE comprovantes SET enviado_por = ?", (adm["nome"],))
    longe = [n for n in tarefas.notificacoes(con, adm, dt.datetime(2026, 11, 20, 9, 0)) if "comprovante" in n["texto"]]
    perto = [n for n in tarefas.notificacoes(con, adm, dt.datetime(2026, 11, 29, 9, 0)) if "comprovante" in n["texto"]]
    con.close()
    assert not longe and len(perto) == 1 and "expira(m) em 3 dias" in perto[0]["texto"] and perto[0]["url_tarefa"] == t["id"]
    assert admin.get("/tarefas").status_code == 200
