"""Aba Análise (04/12/2026): leitores, gravação sem duplicar, natureza, indicadores e alertas. Dados FICTÍCIOS."""
import datetime as dt
import io
import pathlib
import sys
from contextlib import closing

import openpyxl
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import analise, db  # noqa: E402
from sistema_web import analise_leitores as AL  # noqa: E402

CNPJ = "12345678000195"
CNPJ_FMT = "12.345.678/0001-95"
D = dt.datetime

# código, classificação, descrição, anterior, débito, crédito, atual (reais)
PLANO = [
    (1, "1", "ATIVO", 0, 0, 0, 0), (2, "1.1", "ATIVO CIRCULANTE", 0, 0, 0, 0), (3, "1.1.1", "DISPONÍVEL", 0, 0, 0, 0),
    (4, "1.1.1.01", "BANCOS", 0, 0, 0, 0), (5, "1.1.1.01.0001", "BANCO ALFA", 1000, 500, 200, 1300),
    (10, "2", "PASSIVO", 0, 0, 0, 0), (11, "2.1", "PASSIVO CIRCULANTE", 0, 0, 0, 0),
    (12, "2.1.1", "FORNECEDORES", -300, 50, 100, -350), (13, "2.3", "PATRIMÔNIO LÍQUIDO", 0, 0, 0, 0),
    (14, "2.3.1", "CAPITAL SOCIAL", -700, 0, 0, -700),
    (20, "3", "CONTAS DE RESULTADOS - CUSTOS E DESPESAS", 0, 0, 0, 0), (21, "3.1", "DESPESAS OPERACIONAIS", 0, 0, 0, 0),
    (22, "3.1.1", "DESPESAS ADMINISTRATIVAS", 0, 0, 0, 0), (23, "3.1.1.01", "ALUGUEL", 0, 150, 0, 150),
    (24, "3.2", "DIVERSOS", 0, 0, 0, 0), (25, "3.2.01", "TAXAS", 0, 0, 0, 0),
    (30, "4", "CONTAS DE RESULTADO - RECEITAS", 0, 0, 0, 0), (31, "4.1", "RECEITA BRUTA", 0, 0, 0, 0),
    (32, "4.1.1", "VENDAS", 0, 0, 0, 0), (33, "4.1.1.01", "VENDA DE SERVIÇOS", 0, 0, 500, -500),
    (40, "5", "CONTAS DE APURAÇÃO", 0, 0, 0, 0), (41, "5.1", "APURAÇÃO", 0, 0, 0, 0),
    (42, "5.1.3", "CUSTOS DOS SERVIÇOS", 0, 0, 0, 0), (43, "5.1.3.01", "MÃO DE OBRA", 0, 100, 0, 100),
]
# data, número, débito, crédito, valor, histórico
LANC_JAN = [(D(2026, 1, 5), 1, 5, 33, 500.0, "VENDA NF 10"), (D(2026, 1, 10), 2, 23, 5, 150.0, "ALUGUEL JANEIRO"),
            (D(2026, 1, 15), 3, 12, 5, 50.0, "PAGTO FORNECEDOR"), (D(2026, 1, 20), 4, 43, 12, 100.0, "MAO DE OBRA")]


def xlsx(linhas) -> bytes:
    wb = openpyxl.Workbook()
    for l in linhas:
        wb.active.append(l)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def balancete(com_saldo=True, cnpj=CNPJ_FMT, periodo="01/01/2026 - 31/01/2026", ajuste=None) -> bytes:
    linhas = [["Empresa:", "EMPRESA TESTE"], ["C.N.P.J.:", cnpj], ["Período:", periodo], [], ["BALANCETE"], []]
    cab = ["Código", "Classificação", "Descrição da conta"]
    linhas.append(cab + (["Saldo Anterior", "Débito", "Crédito", "Saldo Atual"] if com_saldo else []))
    for cod, cl, ds, *v in PLANO:
        if ajuste and cod in ajuste:
            v = ajuste[cod]
        linhas.append([float(cod), cl, ds] + ([float(x) for x in v] if com_saldo else []))
    linhas.append(["Sistema licenciado para TESTE"])
    return xlsx(linhas)


def razao(lancs, periodo="01/01/2026 - 31/01/2026", cnpj=CNPJ_FMT) -> bytes:
    linhas = [["Empresa:", "EMPRESA TESTE"], ["C.N.P.J.:", cnpj], ["Período:", periodo], ["RAZÃO"],
              ["Data", "Número", "Histórico", "Cta.C.Part.", "Débito", "Crédito", "Saldo"]]
    contas = sorted({x[2] for x in lancs} | {x[3] for x in lancs})
    for c in contas:
        linhas.append(["Conta:", c, "", f"CONTA {c}"])
        for data, num, deb, cred, valor, hist in lancs:
            if deb == c:
                linhas.append([data, num, hist, cred, valor, None, 0.0])
            elif cred == c:
                linhas.append([data, num, hist, deb, None, valor, 0.0])
    return xlsx(linhas)


OFX_SGML = b"""OFXHEADER:100
DATA:OFXSGML
VERSION:102
ENCODING:USASCII

<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>BRL
<BANKACCTFROM><BANKID>0341<BRANCHID>1234<ACCTID>99999-1</BANKACCTFROM>
<BANKTRANLIST><DTSTART>20260101<DTEND>20260131
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20260105120000[-3:BRT]<TRNAMT>500.00<FITID>A1<MEMO>TED RECEBIDA
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260110<TRNAMT>-150,00<FITID>A2<MEMO>ALUGUEL</STMTTRN>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20260115<TRNAMT>-50.00<FITID>A3<NAME>FORNECEDOR X<MEMO>PIX
</BANKTRANLIST><LEDGERBAL><BALAMT>1300.00<DTASOF>20260131</LEDGERBAL></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""


@pytest.fixture
def con(tmp_path):
    caminho = tmp_path / "t.db"
    db.inicializar(caminho)
    c = db.conectar(caminho)
    c.execute("INSERT INTO empresas (cnpj, nome) VALUES (?, 'EMPRESA TESTE')", (CNPJ,))
    c.execute("INSERT INTO empresas (cnpj, nome) VALUES ('11222333000181', 'OUTRA TESTE')")
    yield c
    c.close()


def imp(con, nome, conteudo, empresa=CNPJ, **kw):
    lt = AL.ler(nome, conteudo)
    con.execute("BEGIN IMMEDIATE")
    try:
        r = analise.importar(con, empresa, nome, conteudo, lt, "teste", dt.datetime(2026, 12, 4, 10), **kw)
        con.execute("COMMIT")
        return r
    except Exception:
        con.execute("ROLLBACK")
        raise


# ------------------------------------------------------------------------------------------------ leitores
def test_centavos():
    c = AL.centavos
    assert [c(10.1), c("1.234,56"), c("1,234.56"), c("-10,00"), c("(10,00)"), c("10,00 D"), c("10,00C"),
            c(""), c("abc"), c(0.1 + 0.2)] == [1010, 123456, 123456, -1000, -1000, -1000, 1000, None, None, 30]


def test_balancete_dois_leiautes_e_natureza():
    lt = AL.ler("b.xlsx", balancete())
    assert lt.tipo == "BALANCETE" and lt.cnpj == CNPJ and (lt.periodo_ini, lt.periodo_fim) == ("2026-01-01", "2026-01-31")
    assert len(lt.contas) == len(PLANO) and {s["codigo"]: s["atual"] for s in lt.saldos}[12] == -35000
    assert not next(c for c in lt.contas if c["codigo"] == 4)["analitica"]
    assert "TESTE" not in str(lt.contas)          # rodapé fora
    plano = AL.ler("p.xlsx", balancete(com_saldo=False))
    assert plano.tipo == "PLANO" and not plano.saldos
    nat = analise.naturezas((cl, ds) for _c, cl, ds, *_ in PLANO)
    assert [nat[x] for x in ("1.1.1.01.0001", "2.1.1", "2.3.1", "3.1.1.01", "3.2.01", "4.1.1.01", "5.1.3.01", "5.1")] \
        == ["ATIVO", "PASSIVO", "PL", "DESPESA", "DESPESA", "RECEITA", "CUSTO", "APURACAO"]
    extra = analise.naturezas([("1", "ATIVO"), ("1.1", "DESPESAS PAGAS ANTECIPADAMENTE"), ("2", "PASSIVO"),
                               ("2.1", "RECEITAS DIFERIDAS"), ("2.3", "PATRIMÔNIO LÍQUIDO"), ("3", "DESPESAS"),
                               ("3.1", "PERDAS COM ATIVOS")])
    assert extra == {"1": "ATIVO", "1.1": "ATIVO", "2": "PASSIVO", "2.1": "PASSIVO", "2.3": "PL", "3": "DESPESA",
                     "3.1": "DESPESA"}


def test_modelos_sem_classificacao_e_sem_numero():
    """Outro modelo do ERP (RN, 04/12/2026): Balancete sem Classificação e Razão sem Número."""
    linhas = [["Empresa:", "EMPRESA TESTE"], ["C.N.P.J.:", CNPJ_FMT], ["Período:", "01/01/2026 - 31/01/2026"], [],
              ["BALANCETE"], [], ["Código", "Descrição da conta", "Saldo Anterior", "Débito", "Crédito", "Saldo Atual"],
              [1.0, "ATIVO", 0, 0, 0, 0], [2.0, "   ATIVO CIRCULANTE", 0, 0, 0, 0], [5.0, "      CAIXA GERAL", 0, 0, 0, 0],
              [10.0, "PASSIVO", 0, 0, 0, 0], [13.0, "   PATRIMÔNIO LÍQUIDO", 0, 0, 0, 0],
              [14.0, "      CAPITAL SOCIAL", -700, 0, 0, -700], [20.0, "CUSTOS E DESPESAS", 0, 0, 0, 0],
              [23.0, "   ALUGUEL", 0, 300, 0, 300], ["Sistema licenciado para TESTE"]]
    lt = AL.ler("b.xlsx", xlsx(linhas))
    assert lt.tipo == "BALANCETE" and any("recuo" in a for a in lt.avisos)
    cl = {c["codigo"]: (c["classificacao"], c["analitica"]) for c in lt.contas}
    assert cl == {1: ("1", False), 2: ("1.1", False), 5: ("1.1.1", True), 10: ("2", False), 13: ("2.1", False),
                  14: ("2.1.1", True), 20: ("3", False), 23: ("3.1", True)}
    nat = analise.naturezas((c["classificacao"], c["descricao"]) for c in lt.contas)
    assert (nat["1.1.1"], nat["2.1.1"], nat["3.1"]) == ("ATIVO", "PL", "DESPESA")
    cab = [["Empresa:", "EMPRESA TESTE"], ["C.N.P.J.:", CNPJ_FMT], ["Período:", "01/01/2026 - 31/01/2026"], [],
           ["RAZÃO"], [], ["Data", "Histórico", "Cta.C.Part.", "Débito", "Crédito", "Saldo", "Saldo-Exercício"]]
    corpo = [["Conta:", 5.0, "1.1.1.01.0001", "CAIXA GERAL"], ["SALDO ANTERIOR", 0],
             [D(2026, 1, 10), "ALUGUEL", 23.0, None, 150.0, 0], [D(2026, 1, 10), "ALUGUEL", 23.0, None, 150.0, 0],
             [D(2026, 1, 12), "TARIFA", None, None, 9.9, 0],
             ["Conta:", 23.0, "3.1.1.01", "ALUGUEL"], [D(2026, 1, 10), "ALUGUEL", 5.0, 150.0, None, 0],
             [D(2026, 1, 10), "ALUGUEL", 5.0, 150.0, None, 0]]
    lt = AL.ler("r.xlsx", xlsx(cab + corpo))
    assert lt.tipo == "RAZAO" and (lt.periodo_ini, lt.periodo_fim) == ("2026-01-01", "2026-01-31")
    assert sorted((l["debito"], l["credito"], l["valor"]) for l in lt.lancamentos) ==         [(0, 5, 990), (23, 5, 15000), (23, 5, 15000)]       # dois aluguéis idênticos continuam dois
    vazio = AL.ler("r.xlsx", xlsx(cab + [["Conta:", 5.0, "1.1.1.01.0001", "CAIXA GERAL"], ["SALDO ANTERIOR", 0]]))
    assert vazio.tipo == "RAZAO" and not vazio.lancamentos and vazio.periodo_fim == "2026-01-31"


def test_ofx_sgml_e_recusas():
    lt = AL.ler("extrato.ofx", OFX_SGML)
    assert lt.tipo == "EXTRATO_OFX" and lt.conta_bancaria == {"banco": "0341", "agencia": "1234", "conta": "99999-1"}
    assert [(x["data"], x["valor"], x["fitid"]) for x in lt.extrato] == [
        ("2026-01-05", 50000, "A1"), ("2026-01-10", -15000, "A2"), ("2026-01-15", -5000, "A3")]
    assert lt.extrato[2]["descricao"] == "FORNECEDOR X - PIX" and lt.periodo_ini == "2026-01-01"
    xml = (b'<?xml version="1.0"?><OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKACCTFROM><BANKID>1</BANKID>'
           b'<ACCTID>2</ACCTID></BANKACCTFROM><BANKTRANLIST><STMTTRN><DTPOSTED>20260201</DTPOSTED><TRNAMT>-9.90'
           b'</TRNAMT><FITID>X</FITID><MEMO>TARIFA</MEMO></STMTTRN></BANKTRANLIST></STMTRS></STMTTRNRS>'
           b'</BANKMSGSRSV1></OFX>')
    assert AL.ler("x.ofx", xml).extrato[0]["valor"] == -990
    with pytest.raises(AL.ErroAnalise):
        AL.ler("x.ofx", b'<!DOCTYPE x [<!ENTITY a "b">]><OFX></OFX>')
    with pytest.raises(AL.ErroAnalise):
        AL.ler("x.pdf", b"%PDF")


def test_extrato_planilha_csv_e_mapeamento():
    csv1 = "Data;Histórico;Documento;Crédito;Débito\n01/02/2026;SALDO ANTERIOR;;;\n02/02/2026;PIX RECEBIDO;1;1.000,00;\n" \
           "03/02/2026;TARIFA;;;-12,50\n"
    lt = AL.ler("extrato.csv", csv1.encode("cp1252"))
    assert lt.tipo == "EXTRATO" and [x["valor"] for x in lt.extrato] == [100000, -1250]
    csv2 = "Data Lançamento,Descrição,Valor\n2026-02-05,COMPRA,-30.00\n2026-02-06,ESTORNO,30.00\n"
    assert [x["valor"] for x in AL.ler("e.csv", csv2.encode()).extrato] == [-3000, 3000]
    estranho = xlsx([["Quando", "O que", "Quanto", "Obs"], [D(2026, 2, 7), "SERVICO", -45.5, "x"]])
    lt = AL.ler("e.xlsx", estranho)
    assert lt.tipo == "PRECISA_MAPEAR" and lt.previa["colunas"][:3] == ["Quando", "O que", "Quanto"]
    mapa = {"tipo": "EXTRATO", "cabecalho_linha": 0, "colunas": {"data": 0, "descricao": 1, "valor": 2}}
    lt = AL.ler("e.xlsx", estranho, mapa)
    assert lt.tipo == "EXTRATO" and lt.extrato[0]["valor"] == -4550
    with pytest.raises(AL.ErroAnalise):
        AL.ler("e.xlsx", estranho, {"tipo": "EXTRATO", "colunas": {"descricao": 1}})
    lanc = xlsx([["Dia", "Deb", "Cred", "R$", "Texto"], ["10/02/2026", 23, 5, "1.500,00", "ALUGUEL"],
                 ["11/02/2026", None, None, 9, "sem conta"]])
    mapa_l = {"tipo": "LANCAMENTOS", "cabecalho_linha": 0,
              "colunas": {"data": 0, "debito": 1, "credito": 2, "valor": 3, "historico": 4}}
    lt = AL.ler("l.xlsx", lanc, mapa_l)
    assert lt.tipo == "LANCAMENTOS" and lt.lancamentos[0]["valor"] == 150000 and len(lt.lancamentos) == 1


# ------------------------------------------------------------------------------------------------ gravação
def test_reenvio_mescla_sem_duplicar_e_cnpj(con):
    r = imp(con, "razao.xlsx", razao(LANC_JAN))
    assert (r["tipo"], r["novos"], r["mantidos"]) == ("RAZAO", 4, 0)
    r = imp(con, "razao.xlsx", razao(LANC_JAN))
    assert (r["novos"], r["mantidos"]) == (0, 4) and any("já foi importado" in a for a in r["avisos"])
    r = imp(con, "razao2.xlsx", razao(LANC_JAN + [(D(2026, 1, 25), 5, 23, 5, 150.0, "ALUGUEL EXTRA")]))
    assert (r["novos"], r["mantidos"]) == (1, 4)          # mesmo valor/contas em outro dia: lançamento novo
    assert con.execute("SELECT COUNT(*) FROM analise_lancamentos").fetchone()[0] == 5
    with pytest.raises(AL.ErroAnalise, match="outra empresa"):
        imp(con, "razao.xlsx", razao(LANC_JAN), empresa="11222333000181")
    b = imp(con, "bal.xlsx", balancete())
    assert (b["novos"], b["contas_plano"]) == (len(PLANO), len(PLANO))
    b = imp(con, "bal.xlsx", balancete(ajuste={23: (0, 160, 0, 160)}))
    assert (b["novos"], b["atualizados"], b["mantidos"]) == (0, 1, len(PLANO) - 1)
    with pytest.raises(Exception):
        con.execute("DELETE FROM analise_importacoes")


def test_extrato_ofx_conta_e_desfazer(con):
    r = imp(con, "extrato.ofx", OFX_SGML)
    assert r["novos"] == 3 and imp(con, "extrato.ofx", OFX_SGML)["mantidos"] == 3
    cb = analise.contas_bancarias(con)
    assert len(cb) == 1 and cb[0]["apelido"] == "Banco 0341 ag. 1234 c/c 99999-1"
    csv1 = "Data;Histórico;Valor\n02/02/2026;PIX;10,00\n02/02/2026;PIX;10,00\n"
    with pytest.raises(AL.ErroAnalise, match="conta bancária"):
        imp(con, "e.csv", csv1.encode())
    r = imp(con, "e.csv", csv1.encode(), apelido_conta="Caixa Econômica")
    assert r["novos"] == 2                                  # duas transações iguais no mesmo arquivo: as duas ficam
    con.execute("BEGIN")
    n = analise.desfazer(con, r["id"], "teste", "enviado por engano")
    con.execute("COMMIT")
    assert n["removidos"] == 2
    with pytest.raises(AL.ErroAnalise, match="já foi desfeita"):
        analise.desfazer(con, r["id"], "teste", "de novo sim")
    assert con.execute("SELECT COUNT(*) FROM analise_extrato").fetchone()[0] == 3


def _desfazer(con, iid):
    con.execute("BEGIN")
    n = analise.desfazer(con, iid, "teste", "teste de desfazer")
    con.execute("COMMIT")
    return n


def test_desfazer_preserva_o_que_outra_importacao_ativa_trouxe(con):
    """Revisão de 04/12/2026: desfazer não apaga registro que outra importação ativa também trouxe."""
    r1 = imp(con, "razao.xlsx", razao(LANC_JAN))
    r2 = imp(con, "razao2.xlsx", razao(LANC_JAN + [(D(2026, 1, 25), 5, 23, 5, 150.0, "ALUGUEL EXTRA")]))
    n = _desfazer(con, r1["id"])
    assert (n["removidos"], n["mantidos"]) == (0, 4)
    assert con.execute("SELECT COUNT(*) FROM analise_lancamentos WHERE importacao_id = ?", (r2["id"],)).fetchone()[0] == 5
    assert _desfazer(con, r2["id"])["removidos"] == 5
    assert con.execute("SELECT COUNT(*) FROM analise_lancamentos").fetchone()[0] == 0
    # plano: o Balancete de outro período "mantém" as contas; desfazer o primeiro não tira o plano do segundo
    b1 = imp(con, "b1.xlsx", balancete())
    imp(con, "b2.xlsx", balancete(periodo="01/02/2026 - 28/02/2026"))
    _desfazer(con, b1["id"])
    assert con.execute("SELECT COUNT(*) FROM analise_contas").fetchone()[0] == len(PLANO)
    assert con.execute("SELECT COUNT(*) FROM analise_saldos").fetchone()[0] == len(PLANO)


def test_desfazer_reenvio_restaura_o_saldo_anterior(con):
    b1 = imp(con, "bal.xlsx", balancete())
    b2 = imp(con, "bal.xlsx", balancete(ajuste={23: (0, 160, 0, 160)}))
    assert b2["atualizados"] == 1
    n = _desfazer(con, b2["id"])
    assert (n["restaurados"], n["removidos"]) == (1, 0)
    r = con.execute("SELECT debito, atual, importacao_id FROM analise_saldos WHERE codigo = 23").fetchone()
    assert tuple(r) == (15000, 15000, b1["id"])
    assert con.execute("SELECT COUNT(*) FROM analise_saldos").fetchone()[0] == len(PLANO)
    assert _desfazer(con, b1["id"])["removidos"] == 2 * len(PLANO)       # saldos + contas
    assert con.execute("SELECT COUNT(*) FROM analise_saldos").fetchone()[0] == 0


def test_filtro_de_ate_invalido_cai_no_padrao(con):
    imp(con, "razao.xlsx", razao(LANC_JAN))
    f = analise.normalizar_filtros(con, {"de": "2026-13", "ate": "jan"})
    assert (f["de"], f["ate"]) == ("2026-01", "2026-01")
    assert analise.dados(con, f)["meses"] == ["2026-01"]


# ------------------------------------------------------------------------------------------------ indicadores e alertas
def test_kpis_series_e_alertas(con):
    imp(con, "bal.xlsx", balancete())
    imp(con, "razao.xlsx", razao(LANC_JAN))
    imp(con, "extrato.ofx", OFX_SGML)
    f = analise.normalizar_filtros(con, {"de": "2026-01", "ate": "2026-01"})
    d = analise.dados(con, f)
    k = d["kpis"]
    assert (k["receitas"], k["custos"], k["despesas"], k["resultado"], k["margem"]) == (50000, 10000, 15000, 25000, 50.0)
    assert k["saldo_disponivel"] == 130000 and (k["entradas"], k["saidas"]) == (50000, 20000)
    assert d["caixa"][0]["razao_entradas"] == 50000 and d["caixa"][0]["razao_saidas"] == 20000
    assert k["lancamentos"] == 4 and d["alertas"] == []
    assert d["composicao"]["DESPESA"]["itens"] == [("ALUGUEL", 15000)]

    # extrato x Razão (conta ligada) com uma tarifa que o Razão não tem
    banco = analise.contas_bancarias(con)[0]["id"]
    analise.ligar_conta_contabil(con, banco, 5)
    with pytest.raises(AL.ErroAnalise, match="sintética"):
        analise.ligar_conta_contabil(con, banco, 4)
    tarifa = OFX_SGML.replace(b"</BANKTRANLIST>", b"<STMTTRN><DTPOSTED>20260131<TRNAMT>-10.00<FITID>A4<MEMO>TARIFA\n"
                                                  b"</BANKTRANLIST>")
    imp(con, "extrato2.ofx", tarifa)
    alertas = analise.dados(con, f)["alertas"]
    assert [a["tipo"] for a in alertas] == ["EXTRATO_RAZAO"] and alertas[0]["itens"][0] == \
        {"conta": "01/2026", "a": 29000, "b": 30000}

    # Balancete x Razão: falta um lançamento no Razão; Balancete que não fecha
    con2 = con
    con2.execute("DELETE FROM analise_lancamentos WHERE valor = 10000")
    imp(con, "bal_ruim.xlsx", balancete(periodo="01/01/2026 - 31/01/2026", ajuste={14: (-700, 0, 0, -690)}))
    tipos = {a["tipo"]: a for a in analise.dados(con, f)["alertas"]}
    assert {"RAZAO_BALANCETE", "BALANCETE"} <= set(tipos)
    assert {i["conta"] for i in tipos["RAZAO_BALANCETE"]["itens"]} == {"12 - FORNECEDORES", "43 - MÃO DE OBRA"}


@pytest.mark.parametrize("sem_numero", [False, True])
def test_estornos_e_encerramento_na_evolucao(con, sem_numero):
    imp(con, "bal.xlsx", balancete())
    lancs = LANC_JAN + [
        (D(2026, 1, 23), 5, 33, 5, 30.0, "ESTORNO POR CONTRAPARTIDA"),
        (D(2026, 1, 24), 6, 5, 33, -20.0, "ESTORNO COM VALOR NEGATIVO"),
        (D(2026, 1, 25), 7, 23, 5, -5.0, "ESTORNO DE DESPESA"),
        (D(2026, 1, 31), 8, 33, 14, 450.0, "ZERAMENTO DA CONTA DE RECEITA"),
        (D(2026, 1, 31), 9, 14, 23, 145.0, "ZERAMENTO DA CONTAALUGUEL"),
    ]
    bruto = razao(lancs)
    if sem_numero:
        wb = openpyxl.load_workbook(io.BytesIO(bruto))
        linhas = list(wb.active.values)
        bruto = xlsx([r[:1] + r[2:] if r[0] == "Data" or isinstance(r[0], dt.date) else r for r in linhas])
    imp(con, "razao.xlsx", bruto)
    assert imp(con, "razao.xlsx", bruto)["novos"] == 0

    d = analise.dados(con, analise.normalizar_filtros(con, {}))
    assert d["serie"] == [{"mes": "2026-01", "receitas": 45000, "custos": 10000, "despesas": 14500,
                           "resultado": 20500, "fonte": "Razão/Lançamentos"}]
    assert d["caixa"][0]["razao_entradas"] == 50500
    assert d["caixa"][0]["razao_saidas"] == 25000
    assert d["kpis"]["lancamentos"] == len(lancs)
    assert con.execute("SELECT count(*) FROM analise_lancamentos WHERE valor < 0").fetchone()[0] == 2


def test_reenvio_de_estorno_anterior_importado_sem_sinal(con):
    bruto = razao([(D(2026, 1, 24), 6, 5, 33, -20.0, "ESTORNO")])
    lt = AL.ler("razao.xlsx", bruto)
    lt.lancamentos[0]["valor"] = 2000
    analise.importar(con, CNPJ, "razao.xlsx", bruto, lt, "teste")
    with pytest.raises(AL.ErroAnalise, match="gravados sem o sinal"):
        imp(con, "razao.xlsx", bruto)
    assert [r[0] for r in con.execute("SELECT valor FROM analise_lancamentos")] == [2000]


def test_balancete_mensal_preenche_lacuna_sem_ratear_acumulado(con):
    imp(con, "jan.xlsx", balancete())
    imp(con, "fev.xlsx", balancete(periodo="01/02/2026 - 28/02/2026", ajuste={33: (0, 0, 300, -300)}))
    imp(con, "total.xlsx", balancete(periodo="01/01/2026 - 30/04/2026", ajuste={33: (0, 0, 1500, -1500)}))
    f = analise.normalizar_filtros(con, {"de": "2026-01", "ate": "2026-04"})
    so_balancete = analise.dados(con, f)
    assert [s["receitas"] for s in so_balancete["serie"]] == [50000, 30000, 0, 0]
    assert so_balancete["kpis"]["receitas"] == 150000

    imp(con, "razao.xlsx", razao([(D(2026, 1, 5), 10, 5, 33, 700.0, "VENDA")]))
    atual = analise.dados(con, f)
    assert [s["receitas"] for s in atual["serie"]] == [70000, 30000, 0, 0]
    assert [s["fonte"] for s in atual["serie"]] == ["Razão/Lançamentos", "Balancete mensal", None, None]
    assert atual["kpis"]["receitas"] == 100000


def test_lacunas_balancete_como_fonte_e_correcao_de_natureza(con):
    imp(con, "bal.xlsx", balancete())
    imp(con, "jan.xlsx", razao(LANC_JAN))
    imp(con, "mar.xlsx", razao([(D(2026, 3, 5), 9, 5, 33, 80.0, "VENDA")], periodo="01/03/2026 - 31/03/2026"))
    d = analise.dados(con, analise.normalizar_filtros(con, {}))
    assert any(a["tipo"] == "LACUNA" and "02/2026" in a["titulo"] for a in d["alertas"])
    assert d["meses"] == ["2026-01", "2026-02", "2026-03"] and d["serie"][2]["receitas"] == 8000
    so_bal = analise.dados(con, analise.normalizar_filtros(con, {"de": "2026-01", "ate": "2026-01",
                                                                 "fontes": ["BALANCETE"]}))
    assert so_bal["kpis"]["receitas"] == 50000 and "Balancete" in so_bal["kpis"]["fonte_resultado"][CNPJ]
    analise.corrigir_natureza(con, CNPJ, 23, "CUSTO", "teste")
    d = analise.dados(con, analise.normalizar_filtros(con, {"de": "2026-01", "ate": "2026-01"}))
    assert (d["kpis"]["custos"], d["kpis"]["despesas"]) == (25000, 0)
    imp(con, "bal.xlsx", balancete())                    # reenvio não desfaz a correção manual
    assert analise.contas_empresa(con, CNPJ)[23]["natureza"] == "CUSTO"
    with pytest.raises(AL.ErroAnalise):
        analise.corrigir_natureza(con, CNPJ, 23, "INVENTADA", "teste")
    mov = analise.movimentos(con, analise.normalizar_filtros(con, {}), "lancamentos", busca="ALUGUEL")
    assert mov["total"] == 1 and mov["linhas"][0]["valor"] == 15000


# ------------------------------------------------------------------------------------------------ telas e permissões
from test_sistema_web import admin_logado, colaborador_logado, csrf, ctx  # noqa: E402,F401

ROTAS_GET = ["/analise", "/analise/dados", "/analise/movimentos", "/analise/contas?empresa=" + CNPJ]
ROTAS_POST = ["/analise/importar", "/analise/natureza", "/analise/banco", "/analise/importacao/1/desfazer"]


def test_tela_importacao_e_permissoes(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    html = admin.get("/analise").get_data(as_text=True)
    assert "Nenhum dado importado ainda" in html and 'href="/analise"' in html
    tok = csrf(admin, "/analise")
    r = admin.post("/analise/importar", data={"csrf": tok, "empresa": CNPJ, "arquivo": (io.BytesIO(balancete()), "bal.xlsx")})
    assert r.status_code == 200 and r.json["status"] == "ok" and r.json["novos"] == len(PLANO)
    r = admin.post("/analise/importar", data={"csrf": tok, "empresa": CNPJ, "arquivo": (io.BytesIO(razao(LANC_JAN)), "r.xlsx")})
    assert r.json["novos"] == 4
    r = admin.post("/analise/importar", data={"csrf": tok, "empresa": CNPJ,
                                              "arquivo": (io.BytesIO(b"Data;Hist\xf3rico;Valor\n01/02/2026;PIX;1,00\n"), "e.csv")})
    assert r.json["status"] == "conta"
    estranho = xlsx([["Quando", "O que", "Quanto", "Obs"], [D(2026, 2, 7), "SERVICO", -45.5, "x"]])
    r = admin.post("/analise/importar", data={"csrf": tok, "empresa": CNPJ, "arquivo": (io.BytesIO(estranho), "x.xlsx")})
    assert r.json["status"] == "mapear"
    mapa = {"tipo": "EXTRATO", "cabecalho_linha": 0, "colunas": {"data": 0, "descricao": 1, "valor": 2},
            "assinatura": r.json["previa"]["assinatura"]}
    import json as _json
    r = admin.post("/analise/importar", data={"csrf": tok, "empresa": CNPJ, "conta": "Banco X", "mapa": _json.dumps(mapa),
                                              "arquivo": (io.BytesIO(estranho), "x.xlsx")})
    assert r.json["status"] == "ok" and r.json["novos"] == 1
    r = admin.post("/analise/importar", data={"csrf": tok, "empresa": CNPJ, "conta": "Banco X",   # mapeamento lembrado
                                              "arquivo": (io.BytesIO(estranho), "x2.xlsx")})
    assert r.json["status"] == "ok" and r.json["mantidos"] == 1
    r = admin.post("/analise/importar", data={"csrf": tok, "empresa": "99999999000199",
                                              "arquivo": (io.BytesIO(balancete()), "bal.xlsx")})
    assert r.status_code == 400
    d = admin.get(f"/analise/dados?empresa={CNPJ}&de=2026-01&ate=2026-01").json
    assert d["kpis"]["resultado"] == 25000
    assert admin.get("/analise/movimentos?tipo=extrato").json["total"] == 1
    html = admin.get("/analise").get_data(as_text=True)
    assert "Evolução mensal" in html and "bal.xlsx" in html
    r = admin.post("/analise/natureza", data={"csrf": tok, "empresa": CNPJ, "codigo": "23", "natureza": "CUSTO"})
    assert r.json["status"] == "ok"
    r = admin.post("/analise/importacao/1/desfazer", data={"csrf": tok, "motivo": "teste de desfazer"})
    assert r.status_code == 302
    with closing(db.conectar(app.config["CAMINHO_DB"])) as c:
        assert c.execute("SELECT COUNT(*) FROM analise_saldos").fetchone()[0] == 0
        assert c.execute("SELECT COUNT(*) FROM acessos WHERE evento = 'ANALISE'").fetchone()[0] >= 6

    colab = colaborador_logado(app, admin, "Carla Contábil", "carla", "CONTABIL")
    menu = colab.get("/tarefas"); assert menu.status_code == 200 and "/analise" not in menu.get_data(as_text=True)
    for url in ROTAS_GET:
        assert colab.get(url).status_code == 403, url
    tok_c = csrf(colab, "/minha-senha")
    for url in ROTAS_POST:
        assert colab.post(url, data={"csrf": tok_c}).status_code == 403, url
