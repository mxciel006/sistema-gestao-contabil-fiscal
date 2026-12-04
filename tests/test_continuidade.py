"""Continuidade e permissões (30/11/2026): teste de restauro do backup, cópia da chave das senhas, Chat/NF no
backup e classificação obrigatória de toda rota nova (para ninguém esquecer de proteger uma tela)."""
import datetime as dt
import pathlib
import re
import sqlite3
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import app as app_mod  # noqa: E402
from sistema_web.app import criar_app  # noqa: E402

SENHA = "Sistema@2026"


def _app(tmp_path, destino=None):
    base = tmp_path / "base" / "12345678000195"
    base.mkdir(parents=True)
    (base / "empresa.txt").write_text("Empresa Demo TESTE", encoding="utf-8")
    app = criar_app(tmp_path / "dados", tmp_path / "base", resolver_maquina=False, sincrono=True,
                    destino_backup=destino, relogio=lambda: dt.datetime(2026, 11, 30, 9, 0, 0))
    app.config["TESTING"] = True
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/configurar").get_data(as_text=True)).group(1)
    c.post("/configurar", data={"csrf": tok, "nome": "Teste", "login": "admin", "senha": SENHA, "confirmacao": SENHA})
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").get_data(as_text=True)).group(1)
    c.post("/login", data={"csrf": tok, "usuario": "admin", "senha": SENHA})
    return app, c


def _csrf(c, url="/configuracoes"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).get_data(as_text=True)).group(1)


from test_sistema_web import ctx  # noqa: E402,F401


def test_backup_testa_restauro_e_leva_chat_e_nf(tmp_path):
    destino = tmp_path / "Z_backup"
    app, c = _app(tmp_path, destino)
    dados = app.config["PASTA_DADOS"]
    (dados / "chat" / "1").mkdir(parents=True, exist_ok=True)
    (dados / "chat" / "1" / "anexo.pdf").write_bytes(b"%PDF chat")
    (dados / "nf" / "2").mkdir(parents=True, exist_ok=True)
    (dados / "nf" / "2" / "nota.xml").write_bytes(b"<nfse/>")
    (dados / "comprovantes" / "3").mkdir(parents=True, exist_ok=True)
    (dados / "comprovantes" / "3" / "recibo.pdf").write_bytes(b"%PDF recibo")
    ok, msg = app.extensions["backup"].executar("Teste")
    assert ok and "Restauro testado" in msg and "íntegro" in msg, msg
    assert (destino / "chat" / "1" / "anexo.pdf").exists() and (destino / "nf" / "2" / "nota.xml").exists()
    assert not (destino / "comprovantes").exists()                               # 1 mês: fica fora do backup
    html = c.get("/configuracoes").get_data(as_text=True)
    assert "✓ Restauro testado" in html and "Baixar cópia da chave" in html
    # cópia corrompida: o teste acusa
    copia = app.extensions["backup"].ultimo_backup()
    copia.write_bytes(b"isto nao e um banco sqlite" * 100)
    r = c.post("/configuracoes/testar-restauro", data={"csrf": _csrf(c)})
    assert "Restauro com problema" in c.get(r.headers["Location"]).get_data(as_text=True)


def test_chave_so_para_admin_e_registrada(tmp_path):
    app, c = _app(tmp_path)
    chave = app.config["PASTA_DADOS"] / "chave_senhas.key"
    if not chave.exists():
        chave.write_bytes(b"chave-de-teste")
    r = c.post("/configuracoes/chave", data={"csrf": _csrf(c)})
    assert r.status_code == 200 and r.data == chave.read_bytes() and "attachment" in r.headers["Content-Disposition"]
    con = sqlite3.connect(app.config["CAMINHO_DB"])
    assert con.execute("SELECT COUNT(*) FROM acessos WHERE detalhe LIKE '%cópia da chave%'").fetchone()[0] == 1
    con.close()
    assert "baixar_chave" in app_mod.ENDPOINTS_ADMIN and "testar_restauro" in app_mod.ENDPOINTS_ADMIN


# Rotas abertas a qualquer usuário logado: cada uma confere a permissão por dentro (setor, carteira, dono do dado).
# Toda rota NOVA precisa entrar numa lista (Admin, Despesas, pública ou esta) - senão este teste falha.
LIVRES_COM_CHECAGEM = {
    "tarefa_aguardar_fiscal", "pendencia_responder", "pendencia_cancelar", "pendencias_fiscal_tela",
    "tarefa_banco", "empresa_banco_salvar", "empresa_banco_situacao",
    "tarefa_retificacao", "retificacao_ciencia", "retificacao_cancelar", "lucros_importacao", "lucros_descartar",
    "confronto_previa", "confronto_executar", "confronto_excel", "confronto_word", "danfe_analisar", "danfe_baixar",
    "agenda_concluir", "agenda_tela", "ajuda", "ajuda_pdf", "calculos", "calculos_excel", "carteira_atribuir", "carteira_transferir",
    "chat_anexo", "chat_busca", "chat_grupo_foto", "chat_conversa_api", "chat_direta", "chat_enviar", "chat_lida", "chat_lista_api",
    "chat_mensagem_acao", "chat_novidades", "chat_tela", "comprovante_baixar", "comprovante_enviar",
    "comprovante_remover", "empresa_ficha", "empresa_obrigacao_ajuste", "empresa_perfil_fiscal",
    "empresa_razao", "empresas_lista", "lucros_contas_salvar", "lucros_dados", "lucros_exportar", "lucros_lanctos",
    "lucros_reinf", "lucros_ver", "mva_historico", "mva_historico_salvar", "minha_senha", "minhas_tarefas", "modelo_alternar", "modelo_salvar",
    "modelos_importar", "modelos_lista", "modelos_planilha", "modelos_previa", "nf_abrir", "nf_arquivo", "nf_completar",
    "nf_contas", "nf_enviar", "nf_lanctos", "nf_linha_excluir", "nf_linha_nova", "nf_lote", "nf_lotes", "nf_razao",
    "nf_salvar", "notificacoes_lidas", "painel", "perfil", "perfil_foto", "plano_carregar", "pop_ver", "pops_lista",
    "presenca_sinal", "sair", "socio_salvar", "tarefa_acao", "tarefa_etapa", "tarefa_ver",
    "tarefas_setor", "ver_departamento",
}


def test_toda_rota_tem_classificacao_de_acesso(tmp_path):
    app, _ = _app(tmp_path)
    classificadas = (app_mod.ENDPOINTS_ADMIN | app_mod.ENDPOINTS_DESPESAS | app_mod.ENDPOINTS_PUBLICOS
                     | LIVRES_COM_CHECAGEM)
    rotas = {r.endpoint for r in app.url_map.iter_rules()}
    sem = sorted(rotas - classificadas)
    assert not sem, ("Rota(s) sem classificação de acesso: " + ", ".join(sem) + ". Inclua em ENDPOINTS_ADMIN/"
                     "ENDPOINTS_DESPESAS (app.py) ou, se a rota confere a permissão por dentro, em LIVRES_COM_CHECAGEM.")
    assert not (app_mod.ENDPOINTS_ADMIN & LIVRES_COM_CHECAGEM)


def test_compressao_cache_e_erros_amigaveis(tmp_path):
    """02/12/2026: estáticos versionados ficam no cache do navegador, texto vai comprimido (gzip) e erros comuns
    mostram página em português."""
    import gzip
    from test_sistema_web import admin_logado, csrf, ctx  # noqa: F401
    from sistema_web.app import criar_app
    (tmp_path / "base").mkdir()
    app = criar_app(tmp_path / "dados", tmp_path / "base", resolver_maquina=False, sincrono=True)
    app.config["TESTING"] = True
    c = app.test_client()
    r = c.get("/static/estilo.css?v=1", headers={"Accept-Encoding": "gzip, deflate"})
    assert r.headers["Content-Encoding"] == "gzip" and "immutable" in r.headers["Cache-Control"]
    css = gzip.decompress(r.data)
    assert css.startswith(b"/*") or b"{" in css[:2000]
    assert len(r.data) < len(css) / 3
    r = c.get("/static/estilo.css")                              # sem gzip aceito: arquivo puro, sem cache longo
    assert "Content-Encoding" not in r.headers and "immutable" not in r.headers.get("Cache-Control", "")
    r = c.get("/configurar", headers={"Accept-Encoding": "gzip"})
    assert r.headers.get("Content-Encoding") == "gzip" and r.headers["Cache-Control"] == "no-store"
    assert b"<html" in gzip.decompress(r.data).lower()
    r = c.get("/saude", headers={"Accept-Encoding": "gzip"})     # resposta pequena: sem compressão
    assert "Content-Encoding" not in r.headers


def test_metodo_errado_mostra_pagina_amigavel(ctx):
    from test_sistema_web import admin_logado
    app, _ = ctx
    r = admin_logado(app).put("/tarefas")
    assert r.status_code == 405 and "Ação não disponível" in r.get_data(as_text=True)
