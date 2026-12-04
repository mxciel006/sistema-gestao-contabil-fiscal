"""Arquivos FICTÍCIOS para a aba Análise: Balancete, Razão (planilhas no leiaute do ERP) e extrato OFX.

Gerados de forma determinística (mesma semente = mesmos números) para 2 empresas de demonstração, cobrindo os 12
meses fechados anteriores à data de hoje. O Balancete é calculado a partir do próprio Razão (fecha com ele) e o
extrato espelha a conta bancária do Razão, com UMA tarifa bancária propositalmente não contabilizada, para que o
painel mostre um alerta "extrato x Razão" de exemplo.

Uso direto (só gera os arquivos):  python exemplos/analise_demo.py [pasta]
O seed_demo.py gera e já importa tudo no banco de demonstração.
"""
from __future__ import annotations

import datetime as dt
import io
import random
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import openpyxl

PASTA_PADRAO = Path(__file__).resolve().parent / "analise_demo"

# código reduzido, classificação, descrição (o plano é o mesmo para as duas empresas de demonstração)
PLANO = [
    (1, "1", "ATIVO"), (2, "1.1", "ATIVO CIRCULANTE"), (3, "1.1.1", "DISPONÍVEL"),
    (4, "1.1.1.01", "CAIXA E BANCOS"), (5, "1.1.1.01.0001", "CAIXA GERAL"), (6, "1.1.1.01.0002", "BANCO DEMO C/C"),
    (7, "1.1.2", "CLIENTES"), (8, "1.1.2.01", "DUPLICATAS A RECEBER"),
    (10, "2", "PASSIVO"), (11, "2.1", "PASSIVO CIRCULANTE"), (12, "2.1.1", "FORNECEDORES"),
    (13, "2.1.1.01", "FORNECEDORES NACIONAIS"), (14, "2.1.2", "OBRIGAÇÕES TRIBUTÁRIAS"),
    (15, "2.1.2.01", "IMPOSTOS A RECOLHER"), (16, "2.1.3", "OBRIGAÇÕES TRABALHISTAS"),
    (17, "2.1.3.01", "SALÁRIOS A PAGAR"), (18, "2.3", "PATRIMÔNIO LÍQUIDO"), (19, "2.3.1", "CAPITAL SOCIAL"),
    (20, "2.3.1.01", "CAPITAL SUBSCRITO"),
    (30, "3", "CONTAS DE RESULTADO - CUSTOS E DESPESAS"), (31, "3.1", "DESPESAS OPERACIONAIS"),
    (32, "3.1.1", "DESPESAS ADMINISTRATIVAS"), (33, "3.1.1.01", "ALUGUEL"), (34, "3.1.1.02", "ENERGIA ELÉTRICA"),
    (35, "3.1.1.03", "TELEFONE E INTERNET"), (36, "3.1.1.04", "TARIFAS BANCÁRIAS"),
    (37, "3.1.2", "DESPESAS COM PESSOAL"), (38, "3.1.2.01", "SALÁRIOS"), (39, "3.1.2.02", "ENCARGOS SOCIAIS"),
    (40, "3.1.3", "DESPESAS TRIBUTÁRIAS"), (41, "3.1.3.01", "IMPOSTOS SOBRE VENDAS"),
    (42, "3.2", "CUSTOS"), (43, "3.2.1", "CUSTO DAS MERCADORIAS VENDIDAS"), (44, "3.2.1.01", "CMV"),
    (50, "4", "CONTAS DE RESULTADO - RECEITAS"), (51, "4.1", "RECEITA BRUTA"), (52, "4.1.1", "VENDAS"),
    (53, "4.1.1.01", "VENDA DE MERCADORIAS"), (54, "4.1.1.02", "PRESTAÇÃO DE SERVIÇOS"),
]
ANALITICAS = {c for c, cl, _ in PLANO if cl.count(".") >= 3}
BANCO, CAIXA, CLIENTES, FORN, IMPOSTOS, SAL_PAGAR, CAPITAL = 6, 5, 8, 13, 15, 17, 20
SALDO_INICIAL = {BANCO: 250_000.0, CAPITAL: -250_000.0}   # capital já integralizado antes do período

# cnpj, nome, cnpj formatado, receita mensal base, conta de receita, % de custo, banco do OFX (código, agência, conta)
EMPRESAS = [
    ("12345678000195", "EMPRESA DEMO INDÚSTRIA LTDA", "12.345.678/0001-95", 180_000, 53, 0.46, ("999", "0001", "1234-5")),
    ("98765432000198", "CONSULTORIA FICTÍCIA S.A.", "98.765.432/0001-98", 95_000, 54, 0.12, ("999", "3030", "55555-5")),
]
SAZONAL = [0.82, 0.86, 0.97, 1.0, 1.04, 1.01, 0.95, 1.03, 1.08, 1.12, 1.18, 1.32]   # jan..dez

Lanc = Tuple[dt.date, int, int, int, float, str]   # data, número, débito, crédito, valor, histórico


def meses_fechados(hoje: dt.date, n: int = 12) -> List[Tuple[int, int]]:
    a, m = hoje.year, hoje.month
    saida = []
    for _ in range(n):
        m -= 1
        if m == 0:
            a, m = a - 1, 12
        saida.append((a, m))
    return list(reversed(saida))


def _fim(a: int, m: int) -> dt.date:
    return (dt.date(a + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1))


def lancamentos(emp, meses) -> List[Lanc]:
    cnpj, _nome, _f, base, conta_receita, custo, _b = emp
    rnd = random.Random(int(cnpj[:8]))
    out: List[Lanc] = []
    num = 0

    def lanc(d, deb, cred, valor, hist):
        nonlocal num
        num += 1
        out.append((d, num, deb, cred, round(valor, 2), hist))

    imposto_anterior = 0.0
    folha = base * 0.18
    for i, (a, m) in enumerate(meses):
        fator = SAZONAL[m - 1] * (1 + 0.012 * i) * rnd.uniform(0.95, 1.05)
        receita = base * fator
        notas = rnd.randint(5, 9)
        partes = [rnd.uniform(0.6, 1.4) for _ in range(notas)]
        soma = sum(partes)
        for k, p in enumerate(partes):
            dia = min(28, 2 + k * 3 + rnd.randint(0, 2))
            v = receita * p / soma
            lanc(dt.date(a, m, dia), CLIENTES, conta_receita, v, f"VENDA NF {1000 + num}")
            # recebimento: a maior parte no mês, o resto fica a receber
            if rnd.random() < 0.85:
                lanc(dt.date(a, m, min(28, dia + rnd.randint(1, 6))), BANCO, CLIENTES, v, f"RECEBIMENTO NF {999 + num}")
        if custo:
            compra = receita * custo * rnd.uniform(0.9, 1.1)
            lanc(dt.date(a, m, 6), 44, FORN, compra, "COMPRA DE MERCADORIAS")
            lanc(dt.date(a, m, 20), FORN, BANCO, compra * rnd.uniform(0.85, 1.0), "PAGTO FORNECEDORES")
        lanc(dt.date(a, m, 5), 33, BANCO, 12_000 if conta_receita == 53 else 6_500, "ALUGUEL DO MÊS")
        lanc(dt.date(a, m, 12), 34, BANCO, receita * 0.012 * rnd.uniform(0.9, 1.15), "ENERGIA ELÉTRICA")
        lanc(dt.date(a, m, 14), 35, BANCO, 890.0 if conta_receita == 53 else 640.0, "TELEFONE E INTERNET")
        lanc(dt.date(a, m, 10), 36, BANCO, 89.9, "TARIFA DE MANUTENÇÃO DE CONTA")
        folha *= 1.0 if i % 12 else 1.05
        lanc(_fim(a, m), 38, SAL_PAGAR, folha, "FOLHA DE PAGAMENTO")
        lanc(_fim(a, m), 39, SAL_PAGAR, folha * 0.278, "ENCARGOS SOBRE A FOLHA")
        if i:
            lanc(dt.date(a, m, 5), SAL_PAGAR, BANCO, folha * 1.278, "PAGTO FOLHA E ENCARGOS")
        imposto = receita * (0.0925 if conta_receita == 53 else 0.1133)
        lanc(_fim(a, m), 41, IMPOSTOS, imposto, "PROVISÃO DE IMPOSTOS SOBRE VENDAS")
        if imposto_anterior:
            lanc(dt.date(a, m, 20), IMPOSTOS, BANCO, imposto_anterior, "PAGTO IMPOSTOS DO MÊS ANTERIOR")
        imposto_anterior = imposto
        lanc(dt.date(a, m, 8), CAIXA, BANCO, 1_500.0, "SAQUE PARA CAIXA")
        lanc(dt.date(a, m, 25), 35, CAIXA, rnd.uniform(300, 900), "PEQUENAS DESPESAS PAGAS NO CAIXA")
    return sorted(out, key=lambda x: (x[0], x[1]))


def _xlsx(linhas) -> bytes:
    wb = openpyxl.Workbook()
    for linha in linhas:
        wb.active.append(linha)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def _cabecalho(emp, ini: dt.date, fim: dt.date, titulo: str):
    return [["Empresa:", emp[1]], ["C.N.P.J.:", emp[2]],
            ["Período:", f"{ini:%d/%m/%Y} - {fim:%d/%m/%Y}"], [titulo]]


def razao(emp, lancs: List[Lanc], ini, fim) -> bytes:
    nomes = {c: d for c, _cl, d in PLANO}
    linhas = _cabecalho(emp, ini, fim, "RAZÃO") + [["Data", "Número", "Histórico", "Cta.C.Part.", "Débito",
                                                    "Crédito", "Saldo"]]
    for c in sorted({x[2] for x in lancs} | {x[3] for x in lancs}):
        linhas.append(["Conta:", c, "", nomes[c]])
        saldo = 0.0
        for d, num, deb, cred, valor, hist in lancs:
            if deb == c:
                saldo += valor
                linhas.append([dt.datetime(d.year, d.month, d.day), num, hist, cred, valor, None, round(saldo, 2)])
            elif cred == c:
                saldo -= valor
                linhas.append([dt.datetime(d.year, d.month, d.day), num, hist, deb, None, valor, round(saldo, 2)])
    return _xlsx(linhas)


def balancete(emp, lancs: List[Lanc], ini, fim) -> bytes:
    deb: Dict[int, float] = {}
    cred: Dict[int, float] = {}
    for _d, _n, d, c, v, _h in lancs:
        deb[d] = deb.get(d, 0) + v
        cred[c] = cred.get(c, 0) + v
    classif = {c: cl for c, cl, _ in PLANO}

    def total(cod, mapa):
        cl = classif[cod]
        return round(sum(v for k, v in mapa.items() if classif[k] == cl or classif[k].startswith(cl + ".")), 2)

    linhas = _cabecalho(emp, ini, fim, "BALANCETE") + [[], ["Código", "Classificação", "Descrição da conta",
                                                            "Saldo Anterior", "Débito", "Crédito", "Saldo Atual"]]
    def anterior(cod):
        cl = classif[cod]
        return round(sum(v for k, v in SALDO_INICIAL.items() if classif[k] == cl or classif[k].startswith(cl + ".")), 2)

    for cod, cl, ds in PLANO:
        d, c, ant = total(cod, deb), total(cod, cred), anterior(cod)
        linhas.append([float(cod), cl, ds, ant, d, c, round(ant + d - c, 2)])
    linhas.append(["Relatório de demonstração - dados fictícios"])
    return _xlsx(linhas)


def ofx(emp, lancs: List[Lanc], ini, fim) -> bytes:
    """Extrato da conta BANCO DEMO C/C + uma tarifa avulsa que NÃO está no Razão (gera o alerta de exemplo)."""
    banco, agencia, conta = emp[6]
    movs = []
    for d, num, deb, cred, valor, hist in lancs:
        if BANCO in (deb, cred):
            movs.append((d, valor if deb == BANCO else -valor, f"L{num}", hist))
    meio = ini + (fim - ini) // 2
    movs.append((meio, -45.0, "TARIFA-AVULSA", "TARIFA PIX AVULSA"))
    movs.sort()
    saldo = round(SALDO_INICIAL[BANCO] + sum(m[1] for m in movs), 2)
    corpo = "".join(f"<STMTTRN><TRNTYPE>{'CREDIT' if v > 0 else 'DEBIT'}<DTPOSTED>{d:%Y%m%d}<TRNAMT>{v:.2f}"
                    f"<FITID>{fid}<MEMO>{h}</STMTTRN>\n" for d, v, fid, h in movs)
    texto = ("OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nENCODING:USASCII\n\n"
             "<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>BRL\n"
             f"<BANKACCTFROM><BANKID>{banco}<BRANCHID>{agencia}<ACCTID>{conta}</BANKACCTFROM>\n"
             f"<BANKTRANLIST><DTSTART>{ini:%Y%m%d}<DTEND>{fim:%Y%m%d}\n{corpo}</BANKTRANLIST>"
             f"<LEDGERBAL><BALAMT>{saldo:.2f}<DTASOF>{fim:%Y%m%d}</LEDGERBAL></STMTRS></STMTTRNRS>"
             "</BANKMSGSRSV1></OFX>\n")
    # o OFX SGML declarado como USASCII: tira os acentos dos históricos
    import unicodedata
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return texto.encode("ascii")


def gerar(pasta: Path = PASTA_PADRAO, hoje: dt.date = None) -> List[Tuple[str, str, bytes]]:
    """Gera os arquivos e devolve [(cnpj, nome do arquivo, conteúdo)] na ordem de importação."""
    hoje = hoje or dt.date.today()
    meses = meses_fechados(hoje)
    ini, fim = dt.date(*meses[0], 1), _fim(*meses[-1])
    pasta.mkdir(parents=True, exist_ok=True)
    saida = []
    for emp in EMPRESAS:
        lancs = lancamentos(emp, meses)
        for nome, conteudo in ((f"{emp[0]}_balancete.xlsx", balancete(emp, lancs, ini, fim)),
                               (f"{emp[0]}_razao.xlsx", razao(emp, lancs, ini, fim)),
                               (f"{emp[0]}_extrato.ofx", ofx(emp, lancs, ini, fim))):
            (pasta / nome).write_bytes(conteudo)
            saida.append((emp[0], nome, conteudo))
    return saida


if __name__ == "__main__":
    destino = Path(sys.argv[1]) if len(sys.argv) > 1 else PASTA_PADRAO
    for _c, nome, _b in gerar(destino):
        print("gerado:", destino / nome)
