"""Central de Ajuda e POPs: carga inicial, visibilidade por setor, busca, só Admin edita, versões,
"Ajuda desta tela" e "Como fazer" na etapa. Usa os POPs fictícios de demonstração (sistema_web/pops_iniciais.py)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from despesas_auto import util  # noqa: E402
from sistema_web import db, pops  # noqa: E402
from sistema_web.pops_iniciais import POPS  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401


def carregar(app):
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        return pops.carregar_iniciais(con, POPS, "teste")
    finally:
        con.close()


def test_carga_inicial_valida_e_idempotente(ctx):
    app, _ = ctx
    r = carregar(app)
    assert r["novos"] == len(POPS) and r["existentes"] == 0
    assert carregar(app) == {"novos": 0, "existentes": len(POPS)}
    assert len({p["codigo"] for p in POPS}) == len(POPS)
    linhas = consulta(app, "SELECT * FROM pops")
    assert all(l["situacao"] == "RASCUNHO" and l["fontes"] for l in linhas)   # nada sem fonte
    assert consulta(app, "SELECT COUNT(*) n FROM pop_versoes")[0]["n"] == len(POPS)
    assert pops.itens("## Seção\n1. Passo um\n- detalhe\n2) Passo dois") == [
        {"secao": "Seção"}, {"texto": "Passo um", "detalhes": ["detalhe"]}, {"texto": "Passo dois"}]
    assert pops.links("Vídeo | https://x.y/v\nC:\\pasta\\a.docx") == [
        {"rotulo": "Vídeo", "url": "https://x.y/v"}, {"rotulo": "C:\\pasta\\a.docx", "url": ""}]


def test_visibilidade_busca_edicao_e_atalhos(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carregar(app)
    ids = {r["codigo"]: r["id"] for r in consulta(app, "SELECT id, codigo FROM pops")}
    fis = colaborador_logado(app, admin, "Fabio Fiscal", "fabio", "FISCAL")
    html = fis.get("/pops").get_data(as_text=True)
    assert "SIS-FIS-001" in html and "SIS-GER-002" in html and "SIS-CTB-001" not in html and "SIS-DP-001" not in html
    assert fis.get(f"/pops/{ids['SIS-CTB-001']}").status_code == 403                       # outro setor
    assert fis.get(f"/pops/{ids['ERP-FIS-001']}").status_code == 200
    # busca sem acento
    html = fis.get("/pops?q=vigencia produtos").get_data(as_text=True)
    assert "SIS-FIS-001" in html and "ERP-FIS-001" not in html
    # só Admin edita
    assert fis.get("/pops/novo").status_code == 403
    assert fis.get(f"/pops/{ids['ERP-FIS-001']}/editar").status_code == 403
    tok = csrf(admin, f"/pops/{ids['ERP-FIS-001']}/editar")
    p = consulta(app, "SELECT * FROM pops WHERE codigo = 'ERP-FIS-001'")[0]
    dados = {k: p[k] or "" for k in pops.CAMPOS}
    dados.update(csrf=tok, id=p["id"], situacao="VIGENTE", motivo="revisado com a equipe",
                 links="Vídeo da rotina | https://exemplo.com/video")
    r = admin.post("/pops/salvar", data=dados)
    assert r.status_code == 302
    p = consulta(app, "SELECT * FROM pops WHERE codigo = 'ERP-FIS-001'")[0]
    assert (p["versao"], p["situacao"]) == (2, "VIGENTE")
    html = admin.get(f"/pops/{p['id']}").get_data(as_text=True)
    assert "Histórico de versões" in html and "revisado com a equipe" in html and "https://exemplo.com/video" in html
    assert "versão antiga" in admin.get(f"/pops/{p['id']}/versao/1").get_data(as_text=True)
    assert consulta(app, "SELECT COUNT(*) n FROM pop_versoes WHERE pop_id = ?", p["id"])[0]["n"] == 2
    ruim = dict(dados, passos="", codigo="ERP-FIS-001")
    r = admin.post("/pops/salvar", data=ruim)
    assert "passo a passo" in admin.get(r.headers["Location"]).get_data(as_text=True)
    # "Ajuda desta tela": a tela de Cálculos do Fiscal liga o POP das calculadoras do Fiscal, não o do DP
    html = fis.get("/fiscal/calculos").get_data(as_text=True)
    assert "Ajuda desta tela" in html and "/pops/" in html
    # "Como fazer" na etapa da esteira
    etapas = pops.por_etapa(db.conectar(app.config["CAMINHO_DB"]),
                            consulta(app, "SELECT * FROM usuarios WHERE login = 'admin'")[0])
    assert etapas[util.norm_txt("Importação de extrato")] == ids["SIS-CTB-001"]


def test_conferidos_ficam_vigentes_e_editado_pela_tela_e_mantido(ctx):
    app, _ = ctx
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        pops.carregar_iniciais(con, [p for p in POPS if p["codigo"] != "SIS-GER-003"], "carga inicial (POPs)")
        editado = con.execute("SELECT * FROM pops WHERE codigo = 'SIS-GER-002'").fetchone()
        campos = {k: editado[k] for k in pops.CAMPOS}
        campos["objetivo"] = "Texto do Admin"
        pops.salvar(con, editado["id"], campos, "Ana Admin", "ajuste")
        r = pops.aplicar_conferidos(con, POPS, ("SIS-GER-001", "SIS-GER-002", "SIS-GER-003"), "Sistema", "conferido")
        assert r == {"atualizados": 1, "criados": 1, "mantidos_editados": 1}
        sit = {x["codigo"]: x for x in con.execute("SELECT * FROM pops")}
        assert sit["SIS-GER-001"]["situacao"] == "VIGENTE" and sit["SIS-GER-003"]["situacao"] == "VIGENTE"
        assert sit["SIS-GER-002"]["situacao"] == "RASCUNHO" and sit["SIS-GER-002"]["objetivo"] == "Texto do Admin"
        assert sit["ERP-FIS-001"]["situacao"] == "RASCUNHO"
    finally:
        con.close()
