"""Tela "Como baixar os arquivos do ERP" (aditiva: só conteúdo, sem gravar nada)."""
import pathlib
import re
import shutil

import pytest
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import guia_erp  # noqa: E402
from sistema_web.app import criar_app  # noqa: E402

SENHA = "Sistema@2026"
RAIZ = pathlib.Path(__file__).resolve().parents[1]


def cliente(tmp_path, logar=True):
    base = tmp_path / "base"
    shutil.copytree(RAIZ / "exemplos" / "base_demo", base)
    app = criar_app(tmp_path / "dados", base, resolver_maquina=False, sincrono=True)
    app.config["TESTING"] = True
    c = app.test_client()
    tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/configurar").get_data(as_text=True)).group(1)
    c.post("/configurar", data={"csrf": tok, "nome": "Teste", "login": "admin", "senha": SENHA, "confirmacao": SENHA})
    if logar:
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").get_data(as_text=True)).group(1)
        c.post("/login", data={"csrf": tok, "usuario": "admin", "senha": SENHA})
    return c


def test_exige_login(tmp_path):
    r = cliente(tmp_path, logar=False).get("/como-baixar")
    assert r.status_code == 302 and "/login" in r.headers["Location"]


def test_todas_as_abas(tmp_path):
    c = cliente(tmp_path)
    esperado = {"preparacao": "Salvar como Excel", "balancete": "Relatórios &gt; Balancete",
                "entradas": "Relatórios &gt; Acompanhamentos &gt; Entradas",
                "lancamentos": "LANÇAMENTOS", "problemas": "Checklist antes de enviar"}
    assert set(esperado) == set(guia_erp.IDS)
    for ident, trecho in esperado.items():
        r = c.get(f"/como-baixar?aba={ident}")
        html = r.get_data(as_text=True)
        assert r.status_code == 200 and trecho in html, ident
        assert f'aba={ident}" class="ativo"' in html


def test_lancamentos_caminho_confirmado(tmp_path):
    html = cliente(tmp_path).get("/como-baixar?aba=lancamentos").get_data(as_text=True)
    assert "Relatórios &gt; Acompanhamentos &gt; Lançamentos" in html and "a confirmar pela equipe" not in html
    assert "selecione Lançamentos" in html and "IGNORADO" in html and "Para consulta: Livro Diário" in html


def test_lancamentos_sem_caminho_mostra_a_confirmar(tmp_path, monkeypatch):
    monkeypatch.setattr(guia_erp, "CAMINHO_LANCAMENTOS", None)
    html = cliente(tmp_path).get("/como-baixar?aba=lancamentos").get_data(as_text=True)
    assert "a confirmar pela equipe" in html


def test_aba_invalida_cai_na_primeira(tmp_path):
    html = cliente(tmp_path).get("/como-baixar?aba=<script>").get_data(as_text=True)
    assert "Antes de emitir qualquer relatório" in html and "<script>" not in html


def test_link_na_nova_execucao_e_menu_intacto(tmp_path):
    html = cliente(tmp_path).get("/execucoes/nova").get_data(as_text=True)
    assert 'href="/como-baixar"' in html and "Enviar e analisar" in html
    menus = re.findall(r"<nav[^>]*>(.*?)</nav>", html, re.S)  # menu lateral e abas do módulo Despesas
    assert len(menus) == 2 and all("como-baixar" not in m for m in menus)  # sem item no menu (decisão do usuário)
