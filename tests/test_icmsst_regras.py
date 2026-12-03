"""Regras da calculadora ICMS-ST por NF (01/12/2026): roda o MESMO static/icmsst_regras.js da tela no cscript do
Windows e confere com a CalculadoraMVA.xlsm (aba Testes Referência, setembro/2026, e Cálculo MVA Ajustado)."""
import shutil
import subprocess
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pytest

REGRAS = Path(__file__).resolve().parents[1] / "sistema_web" / "static" / "icmsst_regras.js"
pytestmark = pytest.mark.skipif(shutil.which("cscript") is None, reason="cscript (Windows) indisponível")


def rodar(tmp_path, corpo: str) -> list:
    js = tmp_path / "caso.js"
    js.write_text(REGRAS.read_text(encoding="utf-8") + "\n" + corpo, encoding="utf-16")  # cscript lê UTF-16 com BOM
    saida = subprocess.run(["cscript", "//nologo", "//E:jscript", str(js)], capture_output=True, text=True, timeout=60)
    assert saida.returncode == 0, saida.stdout + saida.stderr
    return saida.stdout.split()


def r2(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# (custo, encargos, ICMS origem, MVA, alíquota destino) da aba Testes Referência; caso 1 vale R$ 287,99 na planilha
CASOS = [(804, 80.4, 4, 101.11, 18), (3296.48, 264.63, 12, 55.61, 18), (718.52, 58.33, 4, 69.76, 4)]


def test_casos_de_referencia_da_planilha(tmp_path):
    corpo = ""
    for c, d, e, f, g in CASOS:   # encargos entram na operação pré-ST e não na base do ICMS próprio (via base IPI 100%)
        corpo += (f"var r = IcmsstRegras.item({{valor: {c}, baseIpi: {d}, aliqIpi: 100, aliqProp: {e}, mvaAj: {f}, "
                  f"aliqSt: {g}}}); WScript.Echo(r.icmsST.toFixed(2) + ';' + r.baseST.toFixed(2));\n")
    saida = rodar(tmp_path, corpo)
    esperado = []
    for c, d, e, f, g in CASOS:   # fórmula I da planilha: ROUND(ROUND((C+D)*(1+F),2)*G - ROUND(C*E,2),2)
        base = r2(Decimal(str(c + d)) * (1 + Decimal(str(f)) / 100))
        st = r2(base * Decimal(str(g)) / 100 - r2(Decimal(str(c)) * Decimal(str(e)) / 100))
        esperado.append(f"{st};{base}")
    assert saida == esperado
    assert saida[0].startswith("287.99;")


def test_mva_ajustado_validacoes_e_recusa(tmp_path):
    saida = rodar(tmp_path, """
var a = IcmsstRegras.mvaAjustado(45, 4, 18); WScript.Echo(a.valor.toFixed(6) + ';' + (a.erro || 'ok'));
var b = IcmsstRegras.mvaAjustado(45, 18, 4); WScript.Echo(b.valor.toFixed(2) + ';' + b.erro);
var c = IcmsstRegras.mvaAjustado(45, 100, 18); WScript.Echo(c.valor + ';' + c.erro);
var d = IcmsstRegras.mvaAjustado(-1, 4, 18); WScript.Echo(d.valor + ';' + d.erro);
var e = IcmsstRegras.item({valor: 100, aliqProp: 18, mvaSt: 45, aliqInter: 18, aliqInterna: 4, aliqSt: 18});
WScript.Echo(e.icmsST + ';' + e.mvaErro + ';' + e.mvaRecusado.toFixed(2));
var f = IcmsstRegras.item({valor: 1000, frete: 50, seguro: 10, despesas: 40, desconto: 100, redProp: 10, aliqProp: 12,
  baseIpi: 1000, aliqIpi: 5, mvaAj: 40, redSt: 0, aliqSt: 18, qtd: 4});
WScript.Echo([f.baseProp, f.icmsProp, f.ipi, f.preST, f.baseST, f.icmsST, f.total, f.stUnit].join(';'));
WScript.Echo(IcmsstRegras.r2(1.005) + ';' + IcmsstRegras.r2(2.675) + ';' + IcmsstRegras.r2(-1.005));
""")
    assert saida[0] == "69.756098;ok"            # exemplo da aba Cálculo MVA Ajustado (45 / 4 / 18)
    assert saida[1] == "23.85;MENOR"              # menor que a MVA original: recusado
    assert saida[2] == "null;ALIQUOTAS" and saida[3] == "null;ALIQUOTAS"
    assert saida[4] == "null;MENOR;23.85"         # item com MVA recusado não calcula ICMS-ST
    # base própria = (1000+50+10+40-100)×0,9 = 900; ICMS 108; IPI 50; pré-ST 1050; base ST 1470; ST 264,60-108
    assert saida[5] == "900;108;50;1050;1470;156.6;1206.6;39.15"
    assert saida[6] == "1.01;2.68;-1.01"          # ROUND do Excel (metade para longe do zero)
