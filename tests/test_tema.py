"""Tema compartilhado: inicialização antecipada, isolamento por usuário e CSP."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from test_sistema_web import admin_logado, colaborador_logado, ctx  # noqa: E402,F401


def test_tema_nas_telas_publicas(ctx):
    app, _ = ctx
    resposta = app.test_client().get("/configurar")
    html = resposta.get_data(as_text=True)
    assert 'data-theme-user="visitante"' in html
    assert html.index("tema.js") < html.index("estilo.css")
    assert "data-tema-alternar" in html
    politica = resposta.headers["Content-Security-Policy"]
    assert "default-src 'self'" in politica and "unsafe-inline" not in politica


def test_tema_compartilhado_e_identidade_por_usuario(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    colega = colaborador_logado(app, admin, "Teste Fiscal", "tema.fiscal", "FISCAL")
    for pagina in ("/", "/configuracoes", "/contabil/calculos", "/chat", "/empresas", "/obrigacoes", "/pops"):
        resposta = admin.get(pagina)
        assert resposta.status_code == 200
        html = resposta.get_data(as_text=True)
        assert 'data-theme-user="1"' in html
        assert html.count("data-tema-alternar") == 1
        assert html.index("tema.js") < html.index("estilo.css")
    html = colega.get("/tarefas").get_data(as_text=True)
    assert 'data-theme-user="2"' in html
