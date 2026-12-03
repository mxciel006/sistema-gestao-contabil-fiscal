"""Regras da calculadora Antecipação (03/12/2026): roda o MESMO static/antecipacao_regras.js da tela no cscript do
Windows e confere com os valores que a própria Calculadora_Antecipacao_500_itens.xlsm calculou e guardou (aba ICMS-ST,
linhas 5, 37 e 69 de outubro/2026; só os números, sem dados do cliente)."""
import shutil
import subprocess
from pathlib import Path

import pytest

REGRAS = Path(__file__).resolve().parents[1] / "sistema_web" / "static" / "antecipacao_regras.js"
pytestmark = pytest.mark.skipif(shutil.which("cscript") is None, reason="cscript (Windows) indisponível")


def rodar(tmp_path, corpo: str) -> list:
    js = tmp_path / "caso.js"
    js.write_text(REGRAS.read_text(encoding="utf-8") + "\n" + corpo, encoding="utf-16")  # cscript lê UTF-16 com BOM
    saida = subprocess.run(["cscript", "//nologo", "//E:jscript", str(js)], capture_output=True, text=True, timeout=60)
    assert saida.returncode == 0, saida.stdout + saida.stderr
    return saida.stdout.split()


# (valor J, quantidade O, interestadual P %, interna AH %) -> valores guardados pela planilha (W, X, Z, AA, AB, AC, AD)
CASOS = [
    ((66.5, 1, 12, 18), (12.845853658536583, 7.98, 71.36585365853658, 4.865853658536584, 66.5, 71.37, 4.865853658536584)),
    ((89.4, 1, 12, 18), (17.26946341463415, 10.728, 95.94146341463416, 6.5414634146341495, 89.4, 95.94, 6.5414634146341495)),
    ((94.4, 8, 12, 18), (18.23531707317073, 11.328, 101.30731707317072, 6.907317073170731, 94.4, 101.31, 0.8634146341463413)),
]


def test_casos_calculados_pela_planilha(tmp_path):
    corpo = ""
    for (j, o, p, ah), _ in CASOS:
        corpo += (f"var r = AntecipacaoRegras.item({{valor: {j}, qtd: {o}, aliqInter: {p}, aliqInterna: {ah}}}); "
                  "WScript.Echo([r.icmsDestino, r.icmsInter, r.base, r.diferencial, r.preST, r.total, r.unitario].join(';'));\n")
    saida = rodar(tmp_path, corpo)
    for linha, (_, esperado) in zip(saida, CASOS):
        valores = [float(v) for v in linha.split(";")]
        for obtido, planilha in zip(valores, esperado):
            assert obtido == pytest.approx(planilha, abs=1e-9)   # etapas sem arredondamento, como a planilha
    assert saida[0].split(";")[5] == "71.37"


def test_pre_st_total_ipi_e_pendencias(tmp_path):
    saida = rodar(tmp_path, """
var a = AntecipacaoRegras.item({valor: 1000, frete: 50, seguro: 10, despesas: 40, desconto: 100, baseIpi: 1000, aliqIpi: 5,
  aliqInter: 12, aliqInterna: 18, qtd: 4});
WScript.Echo([a.ipi, a.preST, AntecipacaoRegras.r2(a.base), AntecipacaoRegras.r2(a.diferencial), a.total].join(';'));
var b = AntecipacaoRegras.item({valor: 56.5, qtd: 1, aliqInterna: 18});
WScript.Echo(b.base + ';' + b.diferencial + ';' + b.total + ';' + b.preST + ';' + b.pendencias.length);
var c = AntecipacaoRegras.item({valor: 100, qtd: 1, aliqInter: 12, aliqInterna: 100});
WScript.Echo(c.base + ';' + c.erro + ';' + c.total);
var d = AntecipacaoRegras.item({valor: 100, qtd: 0, aliqInter: 4, aliqInterna: 18});
WScript.Echo(AntecipacaoRegras.r2(d.diferencial) + ';' + d.unitario + ';' + d.pendencias.join('|').indexOf('Quantidade'));
WScript.Echo(AntecipacaoRegras.r2(1.005) + ';' + AntecipacaoRegras.r2(2.675) + ';' + AntecipacaoRegras.r2(-1.005));
""")
    # base recomposta só com o valor dos produtos: 1000 × 0,88 ÷ 0,82 = 1073,17; diferencial 193,17 − 120 = 73,17;
    # pré-ST = 1000 + 50 + 10 + 40 − 100 + IPI 50 = 1050; total = 1050 + 73,17 = 1123,17
    assert saida[0] == "50;1050;1073.17;73.17;1123.17"
    assert saida[1] == "null;null;null;56.5;1"        # sem alíquota interestadual (ex.: CST 41): fica em branco
    assert saida[2] == "null;INTERNA;null"             # interna >= 100%: em branco, como na planilha
    assert saida[3] == "17.07;null;0"                   # quantidade 0: sem diferencial unitário
    assert saida[4] == "1.01;2.68;-1.01"               # ROUND do Excel (metade para longe do zero)
