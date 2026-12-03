"""Conciliação de Despesas no banco: Razão convertido, carga incremental (novos/atualizados/mantidos), movimento bancário,
conciliação com tolerância e dias úteis, vínculo manual, regras De-Para, trava de competência e exportação.
Dados fictícios (sem dados de clientes)."""
import datetime as dt
import io
import pathlib
import sys
from decimal import Decimal

import openpyxl
import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from despesas_auto import leitores  # noqa: E402
from sistema_web import db, despesas_dados as dd  # noqa: E402
from test_sistema_web import (acessos, admin_logado, colaborador_logado, consulta, csrf, ctx,  # noqa: E402,F401
                              entrar)

CNPJ = "12345678000195"


def xlsx(linhas, aba="Sheet1") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = aba
    for l in linhas:
        ws.append(l)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def razao_ficticio(tmp_path) -> pathlib.Path:
    d = dt.datetime
    linhas = [
        ["Empresa:", "EMPRESA TESTE LTDA"], ["C.N.P.J.:", "12.345.678/0001-95"],
        ["Período:", "01/10/2026 - 31/10/2026"], ["RAZÃO"],
        ["Data", "Número", "Histórico", "Cta.C.Part.", "Débito", "Crédito", "Saldo"],
        ["Conta:", 10, "3.2.1.01.0001", "DESPESA X"],
        [d(2026, 10, 5), 501, "NF 123 FORNECEDOR A", 20, 100.0, None, 100.0],
        ["Conta:", 20, "2.1.3.01.0001", "FORNECEDOR A"],
        [d(2026, 10, 5), 501, "NF 123 FORNECEDOR A", 10, None, 100.0, -100.0],
        ["Conta:", 30, "1.1.1.02.0001", "BANCO"],
        [d(2026, 10, 9), 777, "PGTO DIVERSOS", None, None, 300.0, -300.0],
        ["Conta:", 40, "2.1.3.01.0002", "FORN B"],
        [d(2026, 10, 9), 777, "PGTO DIVERSOS", None, 100.0, None, 100.0],
        ["Conta:", 41, "2.1.3.01.0003", "FORN C"],
        [d(2026, 10, 9), 777, "PGTO DIVERSOS", None, 200.0, None, 200.0],
    ]
    p = tmp_path / "Razao.xlsx"
    p.write_bytes(xlsx(linhas, "Razão"))
    return p


# ------------------------------------------------------------------------------------------- Razão
def test_razao_vira_lancamentos(tmp_path):
    achados = leitores.identificar(razao_ficticio(tmp_path))
    assert len(achados) == 1 and achados[0].tipo == "LANCAMENTOS" and "Razão convertido" in achados[0].motivo
    lancs = {(l.debito, l.credito, l.valor, l.numero) for l in achados[0].dados}
    assert lancs == {(10, 20, 100.0, "501"), (40, 30, 100.0, "777"), (41, 30, 200.0, "777")}   # par contado 1x; 1xN
    assert achados[0].totais["origem"] == "RAZAO" and achados[0].cabecalho.cnpj == CNPJ



# ------------------------------------------------------------------------------------------- carga incremental
def test_lancamentos_upsert_com_resumo(ctx, tmp_path):
    app, _ = ctx
    con = db.conectar(app.config["CAMINHO_DB"])
    achados = leitores.identificar(razao_ficticio(tmp_path))
    assert dd.importar_lancamentos(con, CNPJ, achados) == {"novos": 3, "atualizados": 0, "mantidos": 0, "bloqueados": 0}
    assert dd.importar_lancamentos(con, CNPJ, achados)["mantidos"] == 3
    achados[0].dados[0].historico = "NF 123 FORNECEDOR A - corrigido"
    assert dd.importar_lancamentos(con, CNPJ, achados) == {"novos": 0, "atualizados": 1, "mantidos": 2, "bloqueados": 0}
    assert consulta(app, "SELECT COUNT(*) n FROM lancamentos_contabeis")[0]["n"] == 3


def saida_execucao(pasta: pathlib.Path, comp="2026-10", linhas=None):
    """Conferência (aba Linhas) + Despesas na mesma ordem, como o motor gera."""
    linhas = linhas or [
        ("N1", "123", "FORNECEDOR ALFA LTDA", "11111111000111", dt.datetime(2026, 10, 1), 100.0, dt.datetime(2026, 10, 2)),
        ("N2", "456", "BETA SERVICOS LTDA", "22222222000122", dt.datetime(2026, 10, 3), 250.0, dt.datetime(2026, 10, 5)),
        ("N3", "789", "GAMA MATERIAIS", "33333333000133", dt.datetime(2026, 10, 3), 80.0, dt.datetime(2026, 10, 5)),
    ]
    pasta.mkdir(parents=True, exist_ok=True)
    conf = [["Arquivo", "Linha", "Id", "Número", "Fornecedor", "CNPJ/CPF", "Emissão", "Competência ERP", "Natureza", "Banco",
             "Valor parcela", "DÉBITO", "Descrição débito", "Classif. débito", "Origem do débito", "CRÉDITO", "Descrição crédito",
             "Classif. crédito", "Origem do crédito", "STATUS", "DESTINO", "Motivo"]]
    desp = [["Id", "Número", "Valor parcela", "Razão social fornecedor", "DÉBITO", "Data emissão", "CRÉDITO", "Natureza",
             "Vencimento real", "Valor pago", "Data baixa", "Hist. Baixa"]]
    for i, (id_, num, forn, cnpj, emis, valor, venc) in enumerate(linhas):
        conf.append(["Lancamentos.xls", 10 + i, id_, num, forn, cnpj, emis, "10/2026", "04.01 - Material", "", valor, 350, "",
                     "", "", 2163, "", "", "", "OK", "IMPORTAR", ""])
        desp.append([id_, num, valor, forn, 350, emis, 2163, "04.01 - Material", venc, None, None, None])
    (pasta / f"Conferencia_{CNPJ}_{comp}.xlsx").write_bytes(xlsx(conf, "Linhas"))
    (pasta / f"Despesas_{CNPJ}_{comp}.xlsx").write_bytes(xlsx(desp))


def movimento_ficticio(extra=None) -> bytes:
    cab = ["Data", "Título", "Apelido", "Banco", "Histórico", "O.S", "DÉBITO", "", "CRÉDITO", "Crédito", "Débito", "Saldo"]
    linhas = [cab,
              ["02/10/2026", "123/1", "ALFA", "Itaú", "Fornecedor: ALFA Titulo: 123", None, None, None, None, None, -100.0, None],
              ["07/10/2026", "X9", "BETA SERVICOS", "Itaú", "PGTO TAR BCO", None, None, None, None, None, -250.04, None],
              ["07/10/2026", "789", "GAMA", "Inter", "", None, None, None, None, None, -90.0, None],
              ["07/10/2026", "999", "DESCONHECIDO SA", "Inter", "", None, None, None, None, None, -55.0, None],
              ["07/10/2026", "999", "DESCONHECIDO SA", "Inter", "", None, None, None, None, None, -55.0, None],   # repetida
              ["08/10/2026", "4262", "Cliente Z", "Itaú", "Cliente: Z", 2136, None, None, None, 593.7, None, None]]
    return xlsx(linhas + (extra or []))


def test_linhas_movimento_conciliacao_e_reimportacao(ctx, tmp_path):
    app, _ = ctx
    con = db.conectar(app.config["CAMINHO_DB"])
    pasta = tmp_path / "saida" / CNPJ / "2026-10"
    saida_execucao(pasta)
    assert dd.gravar_linhas_execucao(con, 1, CNPJ, pasta, "2026-10") == {"novos": 3, "atualizados": 0, "mantidos": 0}
    dd.salvar_regra(con, "TAR BCO", "Tarifas bancárias", "Pagamento de tarifa bancária", "teste")
    r = dd.importar_movimento(con, CNPJ, movimento_ficticio(), "mov.xlsx", "teste")
    assert (r["lidas"], r["pagamentos"], r["recebimentos"], r["duplicadas"]) == (6, 4, 1, 1)
    assert (r["casados"], r["divergentes"], r["sem_despesa"]) == (2, 1, 1)
    linhas = {l["numero"]: l for l in dd.linhas(con, CNPJ, "2026-10")}
    assert linhas["123"]["valor_pago"] == "100.00" and linhas["123"]["vinculo"] == "AUTO"      # pelo nº do título
    assert linhas["456"]["valor_pago"] == "250.04"                                              # fornecedor + R$ 0,04
    assert "Itaú" in linhas["456"]["referencia_baixa"] and linhas["789"]["data_baixa"] is None  # 789: valor diverge
    tar = consulta(app, "SELECT categoria, historico_padrao FROM movimento_bancario WHERE titulo = 'X9'")[0]
    assert tar == {"categoria": "Tarifas bancárias", "historico_padrao": "Pagamento de tarifa bancária"}
    # reenviar os mesmos arquivos: nada duplica e as baixas continuam
    assert dd.gravar_linhas_execucao(con, 2, CNPJ, pasta, "2026-10") == {"novos": 0, "atualizados": 0, "mantidos": 3}
    r2 = dd.importar_movimento(con, CNPJ, movimento_ficticio(), "mov.xlsx", "teste")
    assert (r2["novos"], r2["mantidos"]) == (0, 5)
    assert dd.linhas(con, CNPJ, "2026-10", rapido="PAGAS").__len__() == 2
    t = dd.totais(dd.linhas(con, CNPJ, "2026-10"))
    assert (t["provisionado"], t["pago"], t["pendente"]) == (Decimal("430.00"), Decimal("350.04"), Decimal("80.00"))


def test_janela_de_dias_uteis_e_tolerancia(ctx, tmp_path):
    app, _ = ctx
    con = db.conectar(app.config["CAMINHO_DB"])
    assert dd.dias_uteis_entre(dt.date(2026, 10, 2), dt.date(2026, 10, 7), set()) == 3          # sex -> qua
    assert dd.dias_uteis_entre(dt.date(2026, 10, 2), dt.date(2026, 10, 7), {"2026-10-05"}) == 2
    pasta = tmp_path / "saida" / CNPJ / "2026-10"
    saida_execucao(pasta, linhas=[("N1", "", "DELTA COMERCIO", "", dt.datetime(2026, 10, 1), 500.0, dt.datetime(2026, 10, 2))])
    dd.gravar_linhas_execucao(con, 1, CNPJ, pasta, "2026-10")
    fora = [["08/10/2026", "", "DELTA", "Itaú", "", None, None, None, None, None, -500.0, None]]   # 4 dias úteis
    cab = movimento_ficticio()
    wb = openpyxl.load_workbook(io.BytesIO(cab))
    ws = wb.active
    ws.delete_rows(2, ws.max_row)
    for l in fora:
        ws.append(l)
    b = io.BytesIO()
    wb.save(b)
    assert dd.importar_movimento(con, CNPJ, b.getvalue(), "m.xlsx", "t")["casados"] == 0
    dd.salvar_parametros_conciliacao(con, 4, "0,05")
    assert dd.conciliar(con, CNPJ, "2026-10")["casados"] == 1


def test_vinculo_manual_trava_e_exportacao(ctx, tmp_path):
    app, _ = ctx
    con = db.conectar(app.config["CAMINHO_DB"])
    pasta = tmp_path / "saida" / CNPJ / "2026-10"
    saida_execucao(pasta)
    dd.gravar_linhas_execucao(con, 1, CNPJ, pasta, "2026-10")
    dd.importar_movimento(con, CNPJ, movimento_ficticio(), "mov.xlsx", "teste")
    sem = dd.movimentos(con, CNPJ, "2026-10", "SEM_DESPESA")[0]
    gama = next(l for l in dd.linhas(con, CNPJ, "2026-10") if l["numero"] == "789")
    dd.vincular_manual(con, gama["id"], sem["id"])
    assert dd.conciliar(con, CNPJ, "2026-10")["casados"] == 0                                    # manual não é desfeito
    assert consulta(app, "SELECT vinculo FROM despesas_linhas WHERE id = ?", gama["id"])[0]["vinculo"] == "MANUAL"
    with pytest.raises(dd.ErroDespesas):
        dd.vincular_manual(con, gama["id"], sem["id"])                                           # já tem baixa
    dd.fechar(con, CNPJ, "2026-10", "teste")
    with pytest.raises(dd.ErroDespesas, match="fechada"):
        dd.desvincular(con, gama["id"])
    assert dd.importar_movimento(con, CNPJ, movimento_ficticio(), "mov.xlsx", "t")["bloqueados"] == 5
    with pytest.raises(dd.ErroDespesas, match="motivo"):
        dd.reabrir(con, CNPJ, "2026-10", "teste", "")
    dd.reabrir(con, CNPJ, "2026-10", "teste", "correção da nota 789")
    dd.desvincular(con, gama["id"])
    assert consulta(app, "SELECT data_baixa FROM despesas_linhas WHERE id = ?", gama["id"])[0]["data_baixa"] is None
    assert [e["acao"] for e in consulta(app, "SELECT acao FROM competencia_eventos ORDER BY id")] == ["FECHOU", "REABRIU"]
    modelo = pathlib.Path(__file__).resolve().parents[1] / "modelo" / "Despesas9_modelo.xlsx"
    wb = openpyxl.load_workbook(io.BytesIO(dd.exportar_excel(con, CNPJ, "2026-10", modelo, "teste")))
    tot = {r[0]: r[1:4] for r in wb["Totais"].iter_rows(min_row=4, values_only=True)}
    assert tot["TOTAL GERAL"] == (430.0, 350.04, 80.0)
    assert wb.worksheets[0]["A1"].value == "Id" and "Excecoes" in wb.sheetnames


# ------------------------------------------------------------------------------------------- telas e permissões
def test_telas_despesas_e_permissoes(ctx, tmp_path):
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    (pathlib.Path(app.config["PASTA_BASE"]) / CNPJ / "plano_contas.csv").write_text("CODIGO;CLASSIFICACAO;DESCRICAO;ANALITICA\n",
                                                                                  encoding="utf-8")
    pasta = tmp_path / "saida" / CNPJ / "2026-10"
    saida_execucao(pasta)
    dd.gravar_linhas_execucao(con, 1, CNPJ, pasta, "2026-10")
    tok = csrf(admin, "/despesas/movimento")
    r = admin.post("/despesas/movimento", data={"csrf": tok, "cnpj": CNPJ, "arquivo": (io.BytesIO(movimento_ficticio()), "mov.xlsx")},
                   content_type="multipart/form-data")
    html = r.get_data(as_text=True)
    assert "Resultado da importação" in html and "Casados com despesa" in html
    html = admin.get(f"/despesas/linhas?cnpj={CNPJ}&competencia=2026-10").get_data(as_text=True)
    assert "Provisionado" in html and "430,00" in html and "Saídas bancárias sem despesa" in html and "Origem e auditoria" in html
    sem = admin.get(f"/despesas/linhas?cnpj={CNPJ}&competencia=2026-10&rapido=SEM_DESPESA").get_data(as_text=True)
    assert "DESCONHECIDO SA" in sem and "nenhuma despesa em aberto" in sem
    div = admin.get(f"/despesas/linhas?cnpj={CNPJ}&competencia=2026-10&rapido=DIVERGENTES").get_data(as_text=True)
    assert "Vincular</button>" in div and "GAMA MATERIAIS" in div          # candidato: mesmo fornecedor
    tok = csrf(admin, "/despesas/linhas")
    admin.post("/despesas/competencia", data={"csrf": tok, "cnpj": CNPJ, "competencia": "2026-10", "acao": "fechar"})
    assert "competência fechada" in admin.get(f"/despesas/linhas?cnpj={CNPJ}&competencia=2026-10").get_data(as_text=True)
    r = admin.get(f"/despesas/exportar.xlsx?cnpj={CNPJ}&competencia=2026-10")
    assert r.mimetype.endswith("spreadsheetml.sheet")
    assert any(a["evento"] == "DESPESAS" and a["detalhe"].startswith("Fechou a competência 10/2026") for a in acessos(app))
    fiscal = colaborador_logado(app, admin, "Carlos Lima", "carlos", "FISCAL")
    for url in ("/despesas/linhas", "/despesas/movimento", "/despesas/regras"):
        assert fiscal.get(url).status_code == 403, url
