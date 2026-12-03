import datetime as dt, json, tempfile, threading, time
from decimal import Decimal as D
from pathlib import Path
import pytest
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from despesas_auto.seguranca import *

def test_dec():
    assert sum([dec(0.1), dec(0.2)], D(0)) == D("0.30")

def test_config(tmp_path):
    c = carregar_config(tmp_path / "x"); assert c["grupos_excluidos"] == []
    (tmp_path/"x"/"config.json").write_text("{quebrado", encoding="utf-8")
    with pytest.raises(ValueError, match="inválido"): carregar_config(tmp_path/"x")
    (tmp_path/"x"/"config.json").write_text('{"foo":1}', encoding="utf-8")
    with pytest.raises(ValueError, match="desconhecida"): carregar_config(tmp_path/"x")

def test_rodape():
    r = {"total_debitos": 300.0, "total_creditos": 300.0, "qtd_lancamentos": 3}
    assert conferir_lancamentos("a.xls", [D(100)]*3, [D(100)]*3, r, D("0.01")) == []
    with pytest.raises(ErroIntegridade, match="descartada"):
        conferir_lancamentos("a.xls", [D(100)]*2, [D(100)]*2, {"qtd_lancamentos": 3}, D("0.01"))
    with pytest.raises(ErroIntegridade, match="débitos"):
        conferir_lancamentos("a.xls", [D(100)]*2, [D(100)]*3, r, D("0.01"))
    assert conferir_lancamentos("a.xls", [D(100)]*2, [D(100)]*3, r, D("0.01"), bloquear=False)

def test_pagamento_agrupado_nao_duplica():
    d0 = dt.date(2026, 8, 1)
    p = Pgto(10, 99, D("300.00"), dt.date(2026, 8, 20))
    idx = indexar_pagamentos([p])
    tot = D("300.00")
    r = [baixar(idx, 10, d0, D("100.00"), tot, D("0.01")) for _ in range(4)]
    assert [x is p for x in r] == [True, True, True, False]   # 3 parcelas baixadas, a 4ª não existe
    assert p.saldo == 0

def test_pagamento_individual_e_data():
    p = Pgto(10, 99, D("50.00"), dt.date(2026, 7, 1))
    idx = indexar_pagamentos([p])
    assert baixar(idx, 10, dt.date(2026, 8, 1), D("50.00"), D("50.00"), D("0.01")) is None  # pago antes da emissão
    p2 = Pgto(10, 99, D("50.00"), dt.date(2026, 8, 2))
    idx = indexar_pagamentos([p2])
    assert baixar(idx, 10, dt.date(2026, 8, 1), D("50.01"), D("50.01"), D("0.01")) is p2   # tolerância
    assert baixar(idx, 10, dt.date(2026, 8, 1), D("50.00"), D("50.00"), D("0.01")) is None # já usado

def test_pagamento_pelo_numero_do_documento():
    d0, tol = dt.date(2026, 8, 1), D("0.02")
    p = Pgto(10, 99, D("1986.34"), dt.date(2026, 9, 25), historico="REFERENTE A VIVO FAT 0387210928")
    idx = indexar_pagamentos([p])
    assert baixar(idx, 10, d0, D("1802.06"), D("1802.06"), tol) is None                 # sem nº: não casa
    assert baixar(idx, 10, d0, D("1802.06"), D("1802.06"), tol, "387210928") is p        # casa pelo nº (sem zeros)
    assert baixar(idx, 10, d0, D("1802.06"), D("1802.06"), tol, "387210928") is None     # já usado

def test_pagamento_numero_curto_nao_casa():
    p = Pgto(10, 99, D("500.00"), dt.date(2026, 9, 1), historico="REFERENTE A FULANO 15/E")
    idx = indexar_pagamentos([p])
    assert baixar(idx, 10, dt.date(2026, 8, 1), D("300.00"), D("300.00"), D("0.02"), "15") is None  # < 3 dígitos

def test_pagamento_de_outra_nota_nao_casa_por_valor():
    tol, docs = D("0.02"), {"5375", "5568"}
    p = Pgto(10, 99, D("175.00"), dt.date(2026, 9, 28), historico="REFERENTE A TECHMAX 5568/E")
    idx = indexar_pagamentos([p])
    assert baixar(idx, 10, dt.date(2026, 8, 10), D("175.00"), D("175.00"), tol, "5375", docs) is None
    assert baixar(idx, 10, dt.date(2026, 8, 26), D("350.00"), D("350.00"), tol, "5568", docs) is p

def test_tolerancia_arredondamento():
    p = Pgto(10, 99, D("96.52"), dt.date(2026, 9, 18))
    idx = indexar_pagamentos([p])
    assert baixar(idx, 10, dt.date(2026, 8, 15), D("96.50"), D("96.50"), dec(CONFIG_PADRAO["tolerancia_valor"])) is p

def test_backup(tmp_path):
    dest = tmp_path / "Despesas.xlsx"
    salvar_com_backup(lambda t: t.write_text("v1"), dest)
    assert dest.read_text() == "v1" and not (tmp_path/"_backup").exists()
    b = salvar_com_backup(lambda t: t.write_text("v2"), dest)
    assert dest.read_text() == "v2" and b.read_text() == "v1"
    def falha(t): t.write_text("parcial"); raise RuntimeError("queda")
    with pytest.raises(RuntimeError): salvar_com_backup(falha, dest)
    assert dest.read_text() == "v2" and not list(tmp_path.glob("~tmp_*"))   # original intacto, sem lixo

def test_trava(tmp_path):
    with trava_base(tmp_path):
        with pytest.raises(TimeoutError, match="em uso"):
            with trava_base(tmp_path, espera_max=1): pass
    with trava_base(tmp_path): pass   # liberada após o uso
