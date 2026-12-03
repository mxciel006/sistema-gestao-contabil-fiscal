"""Logo da Sistema na tela de entrada, nome "Gestão Contábil e Fiscal" e "Despesas" sem o 9 nas telas do sistema."""
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from test_guia_erp import cliente  # noqa: E402


def test_logo_sgcf_na_entrada(tmp_path):
    c = cliente(tmp_path, logar=False)
    html = c.get("/login").get_data(as_text=True)
    assert 'src="/static/sgcf_simbolo.png?v=' in html and ">D9<" not in html and "Ex-Demo" not in html
    assert "<h1>Gestão Contábil e Fiscal</h1>" in html
    r = c.get("/static/sgcf_simbolo.png")   # selo antigo (logo_sgcf_icone.png) removido em 02/12/2026
    assert r.status_code == 200 and r.data.startswith(b"\x89PNG")


def test_sem_despesas9_nas_telas(tmp_path):
    c = cliente(tmp_path)
    paginas = ["/", "/despesas", "/execucoes/nova", "/historico", "/depara", "/acessos", "/ajuda", "/minha-senha",
               "/senhas", "/agenda", "/configuracoes", "/departamento/CONTABIL", "/departamento/FISCAL",
               "/departamento/DP"]
    paginas += [f"/como-baixar?aba={a}" for a in ("preparacao", "balancete", "entradas", "lancamentos", "problemas")]
    for p in paginas:
        html = c.get(p).get_data(as_text=True)
        visivel = re.sub(r'class="[^"]*"', "", html)  # nomes internos de classe CSS não aparecem ao usuário
        assert "Despesas9" not in visivel and "DESPESAS9" not in visivel, p
        assert "<title>" in html and "Gestão Contábil e Fiscal" in html and "/static/sgcf_simbolo.png?v=" in html, p
        assert "Ex-Demo" not in html, p
    for arq in ("logo_sgcf.png", "logo_sgcf_claro.png", "logo_icone_claro.png"):  # logos anteriores retiradas
        assert c.get(f"/static/{arq}").status_code == 404, arq
    html = c.get("/acessos").get_data(as_text=True)
    assert 'class="tabela-rolagem quadro-log"' in html and "<colgroup>" in html  # rolagem dentro do quadro
    assert c.get("/ajuda/pdf").headers["Content-Disposition"].endswith("Tutorial_Sistema_Despesas.pdf")
