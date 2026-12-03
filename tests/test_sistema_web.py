"""Sistema web - Gestão Contábil e Fiscal: primeiro uso, login individual, bloqueio, sessão, permissões por departamento,
gerenciamento de senhas (senha temporária), ganchos, notificações e log de acessos/atividades."""
import datetime as dt
import re
import sqlite3
import sys
import pathlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import auth, db, gestao  # noqa: E402
from sistema_web.app import criar_app  # noqa: E402

SENHA = "Sistema@2026"
REMOTO = {"REMOTE_ADDR": "10.0.0.77"}


class Relogio:
    def __init__(self):
        self.t = dt.datetime(2026, 11, 17, 9, 0, 0)

    def __call__(self):
        return self.t

    def avancar(self, **kw):
        self.t += dt.timedelta(**kw)


@pytest.fixture
def ctx(tmp_path):
    base = tmp_path / "base" / "12345678000195"
    base.mkdir(parents=True)
    (base / "empresa.txt").write_text("Empresa Demo TESTE", encoding="utf-8")
    rel = Relogio()
    app = criar_app(tmp_path / "dados", tmp_path / "base", relogio=rel, resolver_maquina=False)
    app.config["TESTING"] = True
    return app, rel


def csrf(cliente, url="/login", **kw):
    html = cliente.get(url, **kw).get_data(as_text=True)
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def configurar(app):
    c = app.test_client()
    tok = csrf(c, "/configurar")
    r = c.post("/configurar", data={"csrf": tok, "nome": "Ana Admin", "login": "admin", "senha": SENHA,
                                    "confirmacao": SENHA})
    assert r.status_code == 302
    return c


def entrar(c, senha=SENHA, usuario="admin", **kw):
    tok = csrf(c, **kw)
    return c.post("/login", data={"csrf": tok, "usuario": usuario, "senha": senha}, **kw)


def consulta(app, sql, *args):
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        return [dict(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def na_carteira(app, login, empresa, dep="CONTABIL"):
    """Põe o usuário como responsável da empresa no setor (carteira)."""
    from sistema_web import carteira
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        uid = con.execute("SELECT id FROM usuarios WHERE login = ?", (login,)).fetchone()["id"]
        carteira.definir_responsavel(con, [empresa], dep, uid, "teste")
    finally:
        con.close()


def acessos(app):
    return consulta(app, "SELECT * FROM acessos ORDER BY id")


def admin_logado(app):
    configurar(app)
    c = app.test_client()
    assert entrar(c).status_code == 302
    return c


def criar_colaborador(admin, nome, login, dep):
    """Cria pelo Admin e devolve a senha temporária exibida na tela."""
    tok = csrf(admin, "/senhas")
    html = admin.post("/senhas/usuario", data={"csrf": tok, "nome": nome, "login": login, "perfil": "COLABORADOR",
                                               "departamento": dep}).get_data(as_text=True)
    return re.search(r'class="caminho senha-temp">([^<]+)<', html).group(1)


def colaborador_logado(app, admin, nome, login, dep, nova="SenhaPropria#1"):
    temp = criar_colaborador(admin, nome, login, dep)
    c = app.test_client()
    assert entrar(c, temp, login).status_code == 302
    assert c.get("/").headers["Location"].endswith("/minha-senha")  # troca obrigatória
    tok = csrf(c, "/minha-senha")
    r = c.post("/minha-senha", data={"csrf": tok, "atual": temp, "senha": nova, "confirmacao": nova})
    assert r.status_code == 302
    return c


# ------------------------------------------------------------------------------------------- primeiro uso e login
def test_primeiro_uso_so_no_servidor(ctx):
    app, _ = ctx
    c = app.test_client()
    assert c.get("/", environ_base=REMOTO).headers["Location"].endswith("/configurar")
    assert c.get("/configurar", environ_base=REMOTO).status_code == 403
    assert c.get("/configurar").status_code == 200  # localhost


def test_senha_guardada_so_como_hash(ctx):
    app, _ = ctx
    configurar(app)
    assert SENHA.encode() not in app.config["CAMINHO_DB"].read_bytes()
    assert consulta(app, "SELECT senha_hash FROM usuarios")[0]["senha_hash"].startswith("$argon2id$")


def test_senha_curta_ou_diferente_recusada(ctx):
    app, _ = ctx
    c = app.test_client()
    tok = csrf(c, "/configurar")
    base = {"csrf": tok, "nome": "Ana", "login": "admin"}
    r = c.post("/configurar", data={**base, "senha": "curta", "confirmacao": "curta"})
    assert "pelo menos" in r.get_data(as_text=True)
    r = c.post("/configurar", data={**base, "senha": SENHA, "confirmacao": SENHA + "x"})
    assert "não confere" in r.get_data(as_text=True)
    assert consulta(app, "SELECT COUNT(*) n FROM usuarios")[0]["n"] == 0


def test_login_ok_falha_e_log(ctx):
    app, _ = ctx
    configurar(app)
    c = app.test_client()
    assert c.get("/", environ_base=REMOTO).status_code == 302
    assert entrar(c, "errada", environ_base=REMOTO).status_code == 401
    assert entrar(c, usuario="ninguem", environ_base=REMOTO).status_code == 401
    assert entrar(c, environ_base=REMOTO, usuario="  ADMIN ").status_code == 302  # sem diferenciar maiúsculas
    assert c.get("/", environ_base=REMOTO).status_code == 200
    eventos = [(a["evento"], a["nome"], a["ip"], a["departamento"]) for a in acessos(app)]
    assert ("LOGIN_FALHA", "admin", "10.0.0.77", None) in eventos
    assert ("LOGIN_FALHA", "ninguem", "10.0.0.77", None) in eventos
    assert ("LOGIN_OK", "Ana Admin", "10.0.0.77", "ADMIN") in eventos


def test_usuario_obrigatorio(ctx):
    app, _ = ctx
    configurar(app)
    assert entrar(app.test_client(), usuario=" ").status_code == 400


def test_bloqueio_apos_5_falhas(ctx):
    app, rel = ctx
    configurar(app)
    c = app.test_client()
    for _ in range(auth.MAX_FALHAS):
        assert entrar(c, "errada", environ_base=REMOTO).status_code == 401
    r = entrar(c, environ_base=REMOTO)  # senha certa, mas bloqueado
    assert r.status_code == 429 and "Tente novamente" in r.get_data(as_text=True)
    assert entrar(app.test_client(), environ_base={"REMOTE_ADDR": "10.0.0.78"}).status_code == 302
    rel.avancar(minutes=16)
    assert entrar(c, environ_base=REMOTO).status_code == 302
    assert "LOGIN_BLOQUEADO" in [a["evento"] for a in acessos(app)]


def test_csrf_obrigatorio(ctx):
    app, _ = ctx
    configurar(app)
    c = app.test_client()
    c.get("/login")
    assert c.post("/login", data={"usuario": "admin", "senha": SENHA}).status_code == 400


def test_redirecionamento_externo_ignorado(ctx):
    app, _ = ctx
    configurar(app)
    c = app.test_client()
    tok = csrf(c)
    r = c.post("/login", data={"csrf": tok, "usuario": "admin", "senha": SENHA, "proximo": "//site-externo.com/x"})
    assert r.headers["Location"] == "/"


def test_expira_por_inatividade(ctx):
    app, rel = ctx
    c = admin_logado(app)
    rel.avancar(minutes=59)
    assert c.get("/").status_code == 200
    rel.avancar(minutes=61)
    r = c.get("/")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
    assert acessos(app)[-1]["evento"] == "SESSAO_EXPIRADA"


def test_expira_por_duracao_maxima(ctx):
    app, rel = ctx
    c = admin_logado(app)
    for _ in range(11):
        rel.avancar(minutes=55)
        c.get("/")
    assert c.get("/").status_code == 302


def test_logout(ctx):
    app, _ = ctx
    c = admin_logado(app)
    tok = csrf(c, "/")
    assert c.post("/sair", data={"csrf": tok}).status_code == 302
    assert c.get("/").status_code == 302
    assert acessos(app)[-1]["evento"] == "LOGOUT"


def test_troca_da_propria_senha_derruba_outras_sessoes(ctx):
    app, _ = ctx
    configurar(app)
    remoto = app.test_client()
    entrar(remoto, environ_base=REMOTO)
    local = app.test_client()
    entrar(local)
    tok = csrf(local, "/minha-senha")
    nova = "NovaSenha#2027"
    r = local.post("/minha-senha", data={"csrf": tok, "atual": "errada", "senha": nova, "confirmacao": nova})
    assert "Senha atual incorreta" in r.get_data(as_text=True)
    r = local.post("/minha-senha", data={"csrf": tok, "atual": SENHA, "senha": nova, "confirmacao": nova})
    assert r.status_code == 302
    assert local.get("/").status_code == 200                         # quem trocou continua
    assert remoto.get("/", environ_base=REMOTO).status_code == 302   # a outra sessão sai
    assert entrar(app.test_client(), environ_base=REMOTO).status_code == 401
    assert entrar(app.test_client(), nova, environ_base=REMOTO).status_code == 302


def test_log_somente_inclusao(ctx):
    app, _ = ctx
    configurar(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("INSERT INTO acessos (data_hora, evento, nome) VALUES ('2026-11-17 09:00:00', 'LOGIN_OK', 'x')")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("DELETE FROM acessos")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE acessos SET nome = 'outro'")
    with pytest.raises(sqlite3.DatabaseError):
        con.execute("UPDATE acessos SET departamento = 'FISCAL'")
    con.execute("UPDATE acessos SET maquina = 'PC-01'")  # única coluna preenchida depois
    con.close()


def test_pagina_acessos_filtro_e_csv(ctx):
    app, _ = ctx
    configurar(app)
    c = app.test_client()
    entrar(c, "errada", usuario="joao")
    entrar(c)
    html = c.get("/acessos?evento=LOGIN_FALHA").get_data(as_text=True)
    tabela = html.split("<tbody>")[1]
    assert "joao" in tabela and "Ana Admin" not in tabela
    r = c.get("/acessos.csv")
    texto = r.get_data(as_text=True)
    assert r.mimetype == "text/csv" and texto.startswith("﻿Id;") and "joao" in texto and "Departamento" in texto


def test_empresa_cadastrada_da_base(ctx):
    app, _ = ctx
    assert consulta(app, "SELECT nome FROM empresas WHERE cnpj = '12345678000195'")[0]["nome"] == "Empresa Demo TESTE"


def test_cabecalhos_de_seguranca(ctx):
    app, _ = ctx
    r = app.test_client().get("/login")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["Cache-Control"] == "no-store"


# ------------------------------------------------------------------------------------------- migração da versão anterior
def test_senha_unica_anterior_vira_admin(tmp_path):
    caminho = tmp_path / "dados" / "sistema.db"
    caminho.parent.mkdir()
    con = db.conectar(caminho)
    for n, sql in enumerate(db.MIGRACOES[:4], start=1):
        con.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={n};\nCOMMIT;")
    db.gravar_parametro(con, "senha_hash", auth.hash_senha(SENHA))
    db.gravar_parametro(con, "senha_versao", "3")
    con.execute("INSERT INTO acessos (data_hora, evento, nome) VALUES ('2026-11-16 10:00:00', 'LOGIN_OK', 'Maria')")
    con.close()
    (tmp_path / "base").mkdir()
    app = criar_app(tmp_path / "dados", tmp_path / "base", resolver_maquina=False)
    app.config["TESTING"] = True
    c = app.test_client()
    assert entrar(c).status_code == 302  # mesma senha de antes, usuário 'admin'
    assert c.get("/").status_code == 200
    assert consulta(app, "SELECT * FROM parametros WHERE chave LIKE 'senha%'") == []
    assert "Maria" in c.get("/acessos").get_data(as_text=True)  # histórico antigo preservado
    assert len(consulta(app, "SELECT * FROM ganchos")) == 1
    # rotinas internas retiradas (02/12/2026): as tabelas não existem mais
    assert consulta(app, "SELECT name FROM sqlite_master WHERE name IN ('rotinas', 'rotina_ciclos')") == []


# ------------------------------------------------------------------------------------------- permissões
def test_colaborador_ve_so_o_proprio_departamento(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos = colaborador_logado(app, admin, "Carlos Lima", "carlos", "FISCAL")
    r = carlos.get("/")
    assert r.headers["Location"].endswith("/tarefas")   # tela inicial do colaborador: Minhas tarefas
    html = carlos.get("/departamento/FISCAL").get_data(as_text=True)
    assert "Rotinas das empresas" in html
    assert "Dep. Contábil" not in html and "Gerenciar Senhas" not in html and "Logs de Acesso" not in html
    for url in ("/departamento/CONTABIL", "/departamento/DP", "/acessos", "/acessos.csv", "/senhas",
                "/configuracoes", "/despesas", "/execucoes/nova", "/depara", "/historico"):
        assert carlos.get(url).status_code == 403, url
    negados = [a for a in acessos(app) if a["evento"] == "ACESSO_NEGADO"]
    assert len(negados) == 10 and all(a["nome"] == "Carlos Lima" and a["departamento"] == "FISCAL" for a in negados)
    # rotinas internas retiradas (02/12/2026); a tela Controle de Rotinas já tinha saído (30/11/2026)
    html = carlos.get("/departamento/FISCAL").get_data(as_text=True)
    assert "Geração de Guias" not in html and "Rotinas internas" not in html and "Controle de Rotinas" not in html
    assert carlos.get("/rotinas").status_code == 404


def test_conciliacao_despesas_so_admin(ctx):
    """25/11/2026: o módulo Conciliação de Despesas é exclusivo do Admin (a rotina interna de conciliação saiu em 02/12/2026)."""
    app, _ = ctx
    admin = admin_logado(app)
    roberto = colaborador_logado(app, admin, "Roberto Souza", "roberto", "CONTABIL")
    for url in ("/despesas", "/historico", "/execucoes/nova", "/despesas/linhas", "/despesas/movimento",
                "/despesas/exportar.xlsx", "/depara"):
        assert roberto.get(url).status_code == 403, url
    assert any(a["evento"] == "ACESSO_NEGADO" and "somente Admin" in a["detalhe"] for a in acessos(app))
    assert roberto.get("/departamento/FISCAL").status_code == 403
    assert admin.get("/despesas").status_code == 200
    # card do módulo e item do menu somem para o colaborador
    assert "Conciliação de Despesas" not in roberto.get("/departamento/CONTABIL").get_data(as_text=True)
    assert "Conciliação de Despesas" in admin.get("/departamento/CONTABIL").get_data(as_text=True)
    # a rotina interna "Conciliação de Despesas – conciliação mensal" não existe mais; o módulo continua no menu do Admin
    assert "conciliação mensal" not in admin.get("/departamento/CONTABIL").get_data(as_text=True)
    assert 'href="/despesas"' in admin.get("/departamento/CONTABIL").get_data(as_text=True)

def test_colaborador_nao_faz_acoes_de_admin(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    mariana = colaborador_logado(app, admin, "Mariana Dias", "mariana", "DP")
    tok = csrf(mariana, "/departamento/DP")
    assert mariana.post("/senhas/usuario", data={"csrf": tok, "nome": "Hacker", "login": "hacker",
                                                 "perfil": "ADMIN", "departamento": ""}).status_code == 403
    assert mariana.post("/ganchos/salvar", data={"csrf": tok, "departamento": "DP", "tipo": "LINK",
                                                 "nome": "Site", "url": "https://exemplo.com"}).status_code == 403
    assert consulta(app, "SELECT COUNT(*) n FROM usuarios WHERE login = 'hacker'")[0]["n"] == 0


# ------------------------------------------------------------------------------------------- gerenciar senhas
def test_redefinir_senha_gera_temporaria_e_derruba_sessao(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos = colaborador_logado(app, admin, "Carlos Lima", "carlos", "FISCAL")
    uid = consulta(app, "SELECT id FROM usuarios WHERE login = 'carlos'")[0]["id"]
    html = admin.get(f"/senhas?confirmar={uid}").get_data(as_text=True)
    assert "Gerar senha temporária" in html and "SenhaPropria" not in html
    tok = csrf(admin, "/senhas")
    html = admin.post(f"/senhas/{uid}/redefinir", data={"csrf": tok}).get_data(as_text=True)
    temp = re.search(r'class="caminho senha-temp">([^<]+)<', html).group(1)
    assert re.fullmatch(r"[A-Za-z2-9]{4}-[A-Za-z2-9]{4}-[A-Za-z2-9]{2}", temp)
    assert temp not in admin.get("/senhas").get_data(as_text=True)  # mostrada uma única vez
    assert carlos.get("/departamento/FISCAL").status_code == 302      # sessão antiga encerrada
    assert entrar(app.test_client(), "SenhaPropria#1", "carlos").status_code == 401
    novo = app.test_client()
    assert entrar(novo, temp, "carlos").status_code == 302
    assert novo.get("/tarefas").headers["Location"].endswith("/minha-senha")
    ev = [a for a in acessos(app) if a["evento"] == "SENHA_REDEFINIDA"]
    assert ev and "carlos" in ev[-1]["detalhe"] and temp not in ev[-1]["detalhe"]
    assert temp.encode() not in app.config["CAMINHO_DB"].read_bytes()


def test_desativar_e_ultimo_admin(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos = colaborador_logado(app, admin, "Carlos Lima", "carlos", "FISCAL")
    uid = consulta(app, "SELECT id FROM usuarios WHERE login = 'carlos'")[0]["id"]
    tok = csrf(admin, "/senhas")
    admin.post("/senhas/usuario", data={"csrf": tok, "id": uid, "nome": "Carlos Lima", "perfil": "COLABORADOR",
                                        "departamento": "FISCAL", "ativo": "0"})
    assert carlos.get("/departamento/FISCAL").status_code == 302
    assert entrar(app.test_client(), "SenhaPropria#1", "carlos").status_code == 401
    aid = consulta(app, "SELECT id FROM usuarios WHERE login = 'admin'")[0]["id"]
    r = admin.post("/senhas/usuario", data={"csrf": tok, "id": aid, "nome": "Ana Admin", "perfil": "COLABORADOR",
                                            "departamento": "FISCAL", "ativo": "1"})
    assert "último Admin" in admin.get(r.headers["Location"]).get_data(as_text=True)
    assert consulta(app, "SELECT perfil FROM usuarios WHERE id = ?", aid)[0]["perfil"] == "ADMIN"


# ------------------------------------------------------------------------------------------- ganchos e alertas
def test_rotinas_internas_retiradas(ctx):
    """02/12/2026 (pedido do usuário): sem rotinas internas; ficam só as rotinas das empresas."""
    app, rel = ctx
    admin = admin_logado(app)
    tok = csrf(admin, "/departamento/FISCAL")
    for url in ("/rotinas/salvar", "/rotinas/1/status", "/rotinas/1/excluir"):
        assert admin.post(url, data={"csrf": tok}).status_code in (404, 405), url
    for url in ("/", "/departamento/FISCAL", "/departamento/CONTABIL", "/departamento/DP"):
        html = admin.get(url).get_data(as_text=True)
        assert "Rotinas internas" not in html and "Rotinas do setor" not in html and "Nova rotina" not in html, url
        assert "Ciclos encerrados" not in html, url
    assert "Rotinas das empresas" in admin.get("/departamento/FISCAL").get_data(as_text=True)
    assert admin.get("/despesas").status_code == 200                       # módulo Conciliação de Despesas intacto
    assert not [n for n in gestao.notificacoes(*_con_usuario(app, "admin"), rel()) if n["tipo"] == "atraso"]


def _con_usuario(app, login):
    con = db.conectar(app.config["CAMINHO_DB"])
    return con, con.execute("SELECT * FROM usuarios WHERE login = ?", (login,)).fetchone()


def test_gancho_link_validado(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    tok = csrf(admin, "/departamento/FISCAL")
    r = admin.post("/ganchos/salvar", data={"csrf": tok, "departamento": "FISCAL", "tipo": "LINK",
                                            "nome": "Importador", "url": "javascript:alert(1)"})
    assert "http://" in admin.get(r.headers["Location"]).get_data(as_text=True)
    admin.post("/ganchos/salvar", data={"csrf": tok, "departamento": "FISCAL", "tipo": "LINK",
                                        "nome": "Importador de notas", "url": "https://exemplo.com/notas"})
    html = admin.get("/departamento/FISCAL").get_data(as_text=True)
    assert 'href="https://exemplo.com/notas" target="_blank" rel="noopener noreferrer"' in html
    assert [g["nome"] for g in consulta(app, "SELECT nome FROM ganchos WHERE departamento = 'FISCAL'")] == \
        ["Importador de notas"]


def test_status_e_visualizar_senha(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    colaborador_logado(app, admin, "Wagner", "wagner.contabil", "CONTABIL", nova="SenhaDoWagner#9")
    uid = consulta(app, "SELECT id FROM usuarios WHERE login = 'wagner.contabil'")[0]["id"]
    html = admin.get("/senhas").get_data(as_text=True)
    linha = html.split("wagner.contabil")[1].split("</tr>")[0]
    assert "temporária" not in linha and "definida pelo usuário" in linha  # status atualizado após a troca
    tok = csrf(admin, "/senhas")
    html = admin.post(f"/senhas/{uid}/visualizar", data={"csrf": tok}).get_data(as_text=True)
    assert '<span class="senha-valor senha-visivel">SenhaDoWagner#9</span>' in html
    assert 'title="Ocultar senha"' in html  # olho cortado para voltar a ocultar
    r = admin.post(f"/senhas/{uid}/visualizar", data={"csrf": tok}, headers={"X-Requested-With": "fetch"})
    assert r.get_json() == {"senha": "SenhaDoWagner#9", "disponivel": True}  # botão de olho (sem recarregar)
    assert r.headers["Cache-Control"] == "no-store"
    html = admin.get("/senhas").get_data(as_text=True)
    assert 'class="botao-olho"' in html and 'aria-pressed="false"' in html and ">Visualizar<" not in html
    assert b"SenhaDoWagner#9" not in app.config["CAMINHO_DB"].read_bytes()          # cifrada no banco
    assert (app.config["PASTA_DADOS"] / "chave_senhas.key").exists()                  # chave fora do banco
    assert "SenhaDoWagner#9" not in admin.get("/senhas").get_data(as_text=True)       # só na resposta da consulta
    ev = [a for a in acessos(app) if a["evento"] == "SENHA_VISUALIZADA"]
    assert ev and ev[-1]["detalhe"] == "consultou a senha de wagner.contabil" and ev[-1]["departamento"] == "ADMIN"
    wagner = app.test_client()
    entrar(wagner, "SenhaDoWagner#9", "wagner.contabil")
    tok = csrf(wagner, "/tarefas")
    assert wagner.post(f"/senhas/{uid}/visualizar", data={"csrf": tok}).status_code == 403


def test_senha_anterior_ao_cofre_fica_visivel_apos_login(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    aid = consulta(app, "SELECT id FROM usuarios WHERE login = 'admin'")[0]["id"]
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE usuarios SET senha_cifrada = NULL")  # como no banco migrado da versão anterior
    con.close()
    tok = csrf(admin, "/senhas")
    assert "indisponível (aparece após o próximo login)" in admin.post(f"/senhas/{aid}/visualizar", data={"csrf": tok}).get_data(as_text=True)
    novo = app.test_client()
    entrar(novo)
    tok = csrf(novo, "/senhas")
    assert SENHA in novo.post(f"/senhas/{aid}/visualizar", data={"csrf": tok}).get_data(as_text=True)


def test_notificacoes_marcadas_como_lidas(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    colaborador_logado(app, admin, "Carlos Lima", "carlos", "FISCAL")
    cid = consulta(app, "SELECT id FROM usuarios WHERE login = 'carlos'")[0]["id"]
    tok = csrf(admin, "/senhas")
    admin.post(f"/senhas/{cid}/redefinir", data={"csrf": tok})                 # ação do próprio Admin: não notifica
    html = admin.get("/").get_data(as_text=True)
    assert "badge-notif" not in html and "Senha redefinida: Ana" not in html
    entrar(app.test_client(), "errada", "carlos")                              # evento de outra pessoa: notifica
    html = admin.get("/").get_data(as_text=True)
    assert 'class="badge-notif">1<' in html
    assert admin.post("/notificacoes/lidas", data={"csrf": tok}).get_json() == {"marcadas": 1}
    html = admin.get("/").get_data(as_text=True)
    assert "badge-notif" not in html and "notif-lida" in html and "senha incorreta" in html
    assert admin.post("/notificacoes/lidas", data={"csrf": "x"}).status_code == 400  # exige CSRF
    # evento novo de outra pessoa volta a acender o sino
    entrar(app.test_client(), "errada", "carlos")
    assert 'class="badge-notif">1<' in admin.get("/").get_data(as_text=True)


def test_aba_registrada_sem_repetir(ctx):
    app, rel = ctx
    admin = admin_logado(app)
    admin.get("/departamento/FISCAL")
    admin.get("/departamento/FISCAL")
    rel.avancar(minutes=11)
    admin.get("/departamento/FISCAL")
    abas = [a for a in acessos(app) if a["evento"] == "ACESSOU_ABA" and a["detalhe"] == "Fiscal"]
    assert len(abas) == 2
