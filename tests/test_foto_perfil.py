"""Foto de perfil (30/11/2026): só as 2 imagens da marca, padrão = iniciais, troca própria e pelo Admin, log."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import fotos  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401

RAIZ = pathlib.Path(__file__).resolve().parents[1]


def test_imagens_existem_e_validacao():
    for f in fotos.FOTOS.values():
        assert (RAIZ / "sistema_web" / "static" / f["arquivo"]).stat().st_size > 1000
    assert fotos.validar("") is None and fotos.validar(None) is None and fotos.validar("logo") == "LOGO"
    try:
        fotos.validar("../etc/passwd")
    except fotos.ErroFoto:
        pass
    else:
        raise AssertionError("aceitou imagem fora da lista")


def test_troca_propria_preview_e_log(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    rui = colaborador_logado(app, admin, "Rui Pessoal", "ruip", "DP")
    html = rui.get("/perfil").get_data(as_text=True)
    assert "Meu perfil" in html and "Iniciais do nome" in html and "Ícone Sistema" in html and "Logotipo completo" in html
    assert "pv-icone" in html and "pv-logo" in html and "Meu perfil</a>" in html                  # prévia e menu
    assert 'class="avatar-img"' not in rui.get("/tarefas").get_data(as_text=True)                   # sem foto: iniciais
    tok = csrf(rui, "/perfil")
    assert rui.post("/perfil/foto", data={"csrf": tok, "foto": "LOGO"}).status_code == 302
    assert consulta(app, "SELECT foto FROM usuarios WHERE login = 'ruip'")[0]["foto"] == "LOGO"
    topo = rui.get("/tarefas").get_data(as_text=True)
    assert "foto_logo.png" in topo and 'class="avatar-img"' in topo                               # menu e barra
    import html as _h, json, re                                                                    # mapa do Chat (JSON válido)
    bruto = re.search(r"data-fotos='([^']*)'", topo).group(1)
    mapa = json.loads(_h.unescape(bruto))
    uid_rui = str(consulta(app, "SELECT id FROM usuarios WHERE login = 'ruip'")[0]["id"])
    assert "foto_logo.png" in mapa[uid_rui]
    r = rui.post("/perfil/foto", data={"csrf": tok, "foto": "OUTRA"})
    assert "Escolha uma das imagens" in rui.get(r.headers["Location"]).get_data(as_text=True)
    assert consulta(app, "SELECT foto FROM usuarios WHERE login = 'ruip'")[0]["foto"] == "LOGO"   # inválida não grava
    rui.post("/perfil/foto", data={"csrf": tok, "foto": ""})                                      # volta às iniciais
    assert consulta(app, "SELECT foto FROM usuarios WHERE login = 'ruip'")[0]["foto"] is None
    assert 'class="avatar-img"' not in rui.get("/tarefas").get_data(as_text=True)
    logs = [x["detalhe"] for x in consulta(app, "SELECT detalhe FROM acessos WHERE evento = 'USUARIO'")]
    assert any("própria foto" in d and "Logotipo completo" in d for d in logs) and any("Iniciais" in d for d in logs)


def test_admin_troca_e_remove_foto_de_colaborador(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    rui = colaborador_logado(app, admin, "Rui Pessoal", "ruip", "DP")
    uid = consulta(app, "SELECT id FROM usuarios WHERE login = 'ruip'")[0]["id"]
    html = admin.get("/senhas").get_data(as_text=True)
    assert "Salvar foto" in html and f"/senhas/{uid}/foto" in html
    tok = csrf(admin, "/senhas")
    admin.post(f"/senhas/{uid}/foto", data={"csrf": tok, "foto": "ICONE"})
    assert consulta(app, "SELECT foto FROM usuarios WHERE id = ?", uid)[0]["foto"] == "ICONE"
    admin.post(f"/senhas/{uid}/foto", data={"csrf": tok, "foto": ""})
    assert consulta(app, "SELECT foto FROM usuarios WHERE id = ?", uid)[0]["foto"] is None
    assert any("foto de perfil de ruip" in x["detalhe"] for x in consulta(app, "SELECT detalhe FROM acessos WHERE evento = 'USUARIO'"))
    # colaborador não mexe na foto de outra pessoa
    tok = csrf(rui, "/perfil")
    assert rui.post(f"/senhas/{uid}/foto", data={"csrf": tok, "foto": "LOGO"}).status_code == 403
    assert admin.post("/senhas/99999/foto", data={"csrf": csrf(admin, "/senhas"), "foto": ""}).status_code == 404
