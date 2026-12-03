"""Exclusão de usuários (25/11/2026): só Admin; travas (própria conta e último Admin); confirmação pelo login;
vínculos liberados (carteira, tarefas abertas/revisão, revisões); histórico intacto com "(conta excluída)";
restauração por 20 dias e expurgo depois (login liberado); desativar também libera os vínculos."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx, entrar  # noqa: E402,F401
from test_tarefas_web import EMPRESAS, acao, preparar, tarefa_de  # noqa: E402

NF = "Lançamento de NF"


def gerar(admin, comp="2026-10"):
    tok = csrf(admin, "/configuracoes")
    admin.post("/tarefas/gerar", data={"csrf": tok, "competencia": comp})


def excluir(admin, uid, confirmacao):
    tok = csrf(admin, f"/senhas?excluir={uid}")
    r = admin.post(f"/senhas/{uid}/excluir", data={"csrf": tok, "confirmacao": confirmacao})
    return admin.get(r.headers["Location"]).get_data(as_text=True)


def test_excluir_restaurar_e_expurgar(ctx):
    app, rel = ctx
    admin = admin_logado(app)
    carlos, ana, _rob, ids = preparar(app, admin)
    gerar(admin)
    cnpjs = [e[0] for e in EMPRESAS]
    # Carlos conclui uma tarefa (histórico), deixa outra em revisão e a Ana revisa uma terceira
    t1, t2 = tarefa_de(app, cnpjs[0], NF), tarefa_de(app, cnpjs[1], NF)
    for a in ("INICIAR", "ENVIAR"):
        acao(carlos, t1["id"], a)
        acao(carlos, t2["id"], a)
    acao(ana, t1["id"], "ASSUMIR")
    acao(ana, t1["id"], "APROVAR")                                       # t1 concluída por Carlos, revisada pela Ana
    acao(ana, t2["id"], "ASSUMIR")                                       # t2 em revisão com a Ana
    # só o Admin: colaborador recebe 403 na tela e na rota
    tok = csrf(ana, "/tarefas")
    assert ana.post(f"/senhas/{ids['carlos']}/excluir", data={"csrf": tok, "confirmacao": "carlos"}).status_code == 403
    assert ana.get(f"/senhas?excluir={ids['carlos']}").status_code == 403
    # tela de confirmação com os vínculos
    html = admin.get(f"/senhas?excluir={ids['carlos']}").get_data(as_text=True)
    assert "3 empresa(s) da carteira" in html and "20 dias" in html
    assert "digite o login" in html
    # confirmação errada não exclui
    assert "digite exatamente o login" in excluir(admin, ids["carlos"], "carl")
    # travas: própria conta e último Admin
    admin_id = consulta(app, "SELECT id FROM usuarios WHERE perfil = 'ADMIN'")[0]["id"]
    assert "Usuário não encontrado" in excluir(admin, admin_id, "admin") or \
        "própria conta" in excluir(admin, admin_id, "admin")
    # exclui o Carlos
    html = excluir(admin, ids["carlos"], "carlos")
    assert "foi excluído(a)" in html and "3 empresa(s) da carteira" in html
    assert not consulta(app, "SELECT 1 FROM carteira WHERE usuario_id = ?", ids["carlos"])
    assert consulta(app, "SELECT COUNT(*) n FROM empresas")[0]["n"] >= len(EMPRESAS)              # cadastros intactos
    assert tarefa_de(app, cnpjs[1], NF)["responsavel_id"] is None                                 # em revisão: sem resp.
    assert tarefa_de(app, cnpjs[1], NF)["status"] == "REVISAO"
    concl = tarefa_de(app, cnpjs[0], NF)
    assert concl["status"] == "CONCLUIDA" and concl["responsavel_id"] == ids["carlos"]           # histórico ligado
    assert consulta(app, "SELECT 1 FROM tarefa_eventos WHERE tarefa_id = ? AND usuario = 'Carlos Lima'", t1["id"])
    assert consulta(app, "SELECT 1 FROM carteira_historico WHERE de_usuario = 'Carlos Lima' AND para_usuario IS NULL")
    pag = admin.get(f"/tarefas/{t1['id']}").get_data(as_text=True)
    assert "Carlos Lima (conta excluída)" in pag
    # some das listas e não entra mais
    senhas = admin.get("/senhas").get_data(as_text=True)
    assert "Excluídos" in senhas and "restaurável até" in senhas
    assert carlos.get("/tarefas").status_code == 302
    # login não pode ser reaproveitado enquanto restaurável
    tok = csrf(admin, "/senhas")
    r = admin.post("/senhas/usuario", data={"csrf": tok, "login": "carlos", "nome": "Carlos Novo",
                                            "perfil": "COLABORADOR", "departamento": "FISCAL"})
    assert "ainda pode ser restaurado" in admin.get(r.headers["Location"]).get_data(as_text=True)
    # restaurar: volta ativo, sem os vínculos
    tok = csrf(admin, "/senhas")
    html = admin.get(admin.post(f"/senhas/{ids['carlos']}/restaurar", data={"csrf": tok}).headers["Location"]
                     ).get_data(as_text=True)
    assert "foi restaurado(a)" in html
    u = consulta(app, "SELECT * FROM usuarios WHERE id = ?", ids["carlos"])[0]
    assert u["ativo"] == 1 and u["excluido_em"] is None
    assert not consulta(app, "SELECT 1 FROM carteira WHERE usuario_id = ?", ids["carlos"])
    # exclui de novo e passa 21 dias: expurgo (login livre, não restaura mais)
    excluir(admin, ids["carlos"], "carlos")
    rel.avancar(days=21)
    admin = app.test_client()                                          # sessão do Admin expirou (21 dias)
    assert entrar(admin).status_code == 302
    html = admin.get("/senhas").get_data(as_text=True)
    assert "excluído permanentemente" in html
    u = consulta(app, "SELECT * FROM usuarios WHERE id = ?", ids["carlos"])[0]
    assert u["login"] == f"#excluido-{ids['carlos']}" and u["expurgado_em"] and u["senha_hash"] == "!"
    tok = csrf(admin, "/senhas")
    assert admin.post(f"/senhas/{ids['carlos']}/restaurar", data={"csrf": tok}).status_code == 302
    assert consulta(app, "SELECT excluido_em FROM usuarios WHERE id = ?", ids["carlos"])[0]["excluido_em"]
    r = admin.post("/senhas/usuario", data={"csrf": tok, "login": "carlos", "nome": "Carlos Novo",
                                            "perfil": "COLABORADOR", "departamento": "FISCAL"})
    assert r.status_code == 200 and "Carlos Novo" in r.get_data(as_text=True)                  # login reaproveitado
    assert "Carlos Lima (conta excluída)" in admin.get(f"/tarefas/{t1['id']}").get_data(as_text=True)


def test_desativar_libera_vinculos_e_travas(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    _carlos, _ana, _rob, ids = preparar(app, admin)
    gerar(admin)
    rob = consulta(app, "SELECT * FROM usuarios WHERE id = ?", ids["roberto"])[0]
    assert consulta(app, "SELECT COUNT(*) n FROM carteira WHERE usuario_id = ?", ids["roberto"])[0]["n"] == 2
    html = admin.get(f"/senhas?editar={ids['roberto']}").get_data(as_text=True)
    assert "Ao desativar, ficam sem responsável: 2 empresa(s)" in html
    tok = csrf(admin, "/senhas")
    r = admin.post("/senhas/usuario", data={"csrf": tok, "id": ids["roberto"], "login": "roberto", "nome": rob["nome"],
                                            "perfil": "COLABORADOR", "departamento": "CONTABIL", "ativo": "0"})
    html = admin.get(r.headers["Location"]).get_data(as_text=True)
    assert "Usuário desativado. Ficaram sem responsável: 2 empresa(s)" in html
    assert not consulta(app, "SELECT 1 FROM carteira WHERE usuario_id = ?", ids["roberto"])
    assert not consulta(app, "SELECT 1 FROM tarefas WHERE responsavel_id = ? AND status <> 'CONCLUIDA'", ids["roberto"])
    # o Admin não desativa a si mesmo
    admin_u = consulta(app, "SELECT * FROM usuarios WHERE perfil = 'ADMIN'")[0]
    r = admin.post("/senhas/usuario", data={"csrf": tok, "id": admin_u["id"], "login": admin_u["login"],
                                            "nome": admin_u["nome"], "perfil": "ADMIN", "departamento": "", "ativo": "0"})
    assert "própria conta" in admin.get(r.headers["Location"]).get_data(as_text=True)
    assert consulta(app, "SELECT ativo FROM usuarios WHERE id = ?", admin_u["id"])[0]["ativo"] == 1
