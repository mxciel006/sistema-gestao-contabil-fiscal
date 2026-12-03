"""Fase 3: leitura da planilha de Conferência, filtros e PDF (sem rede)."""
import datetime as dt
import pathlib
import sys

from openpyxl import Workbook

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import conferencia  # noqa: E402
from test_execucoes_web import montar_app  # noqa: E402,F401


def planilha(tmp_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Resumo"
    for linha in [("TOTAIS E BATIMENTO", None), ("Valor para IMPORTAR R$", 5931.19), ("Parcelas", 8),
                  ("Batimento origem = importar + segregado", "OK (1 = 1)"), ("Rodapé", "DIVERGENTE x")]:
        ws.append(linha)
    ws = wb.create_sheet("Linhas")
    ws.append(["Id", "Fornecedor", "Emissão", "Valor parcela", "STATUS", "DESTINO"])
    ws.append([1, "ACME", dt.datetime(2026, 9, 22), 4400, "OK", "IMPORTAR"])
    ws.append([2, "Beta Ltda", dt.datetime(2026, 9, 3), 1234.5, "REVISAR", "SEGREGADO"])
    ws = wb.create_sheet("Inconsistencias")
    ws.append(["Id", "Detalhe", "Diferença (R$)"])
    ws.append([2, "valor difere", -0.01])
    caminho = tmp_path / "Conferencia_x_2026-09.xlsx"
    wb.save(caminho)
    return caminho


def test_ler_formata_em_padrao_brasileiro(tmp_path):
    conf = conferencia.ler(planilha(tmp_path))
    assert conf.resumo[0].titulo == "TOTAIS E BATIMENTO"
    assert conf.valor_resumo("Valor para IMPORTAR R$") == "5.931,19"
    assert conf.valor_resumo("Parcelas") == "8"
    classes = {k: c for k, _, c in conf.resumo[0].itens}
    assert classes["Batimento origem = importar + segregado"] == "ok" and classes["Rodapé"] == "divergente"
    lin = conf.tabela("Linhas")
    assert lin.linhas[0] == ["1", "ACME", "22/09/2026", "4.400,00", "OK", "IMPORTAR"]
    assert lin.linhas[1][3] == "1.234,50"
    assert conf.tabela("Inconsistencias").linhas[0][2] == "-0,01"


def test_filtros(tmp_path):
    lin = conferencia.ler(planilha(tmp_path)).tabela("Linhas")
    assert len(conferencia.filtrar_linhas(lin, destino="IMPORTAR")) == 1
    assert len(conferencia.filtrar_linhas(lin, status="REVISAR")) == 1
    assert conferencia.filtrar_linhas(lin, busca="beta")[0][1] == "Beta Ltda"
    assert conferencia.filtrar_linhas(lin, destino="IMPORTAR", status="REVISAR") == []


def test_pdf(tmp_path):
    pdf = conferencia.gerar_pdf(conferencia.ler(planilha(tmp_path)), "Conferência 09/2026", "sub", "rodapé")
    assert pdf.startswith(b"%PDF") and len(pdf) > 2000


