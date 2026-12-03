"""Execução sem interface (agendamentos / uso avançado).

Uso:
    python processar_cli.py --entrada "C:\\Fechamento\\Empresa Demo\\2026-09"
    python processar_cli.py --entrada PASTA [--saida PASTA] [--cnpj 12345678000195] [--competencia 09/2026]
                            [--manter-fiscal] [--manter-lancados] [--recalcular]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from despesas_auto import VERSAO, pipeline, regras, util

RAIZ = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
PASTA_APP = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Preenche a Despesas9 (DÉBITO/CRÉDITO) a partir dos arquivos da empresa.")
    ap.add_argument("--entrada", required=True, help="pasta com os arquivos do mês (ERP + relatórios do ERP)")
    ap.add_argument("--saida", help="pasta de saída (padrão: <entrada>\\Saida_Automacao)")
    ap.add_argument("--base", help="pasta da base de conhecimento (padrão: <pasta do programa>\\base)")
    ap.add_argument("--cnpj", help="CNPJ da empresa (obrigatório se a pasta tiver relatórios de mais de uma empresa)")
    ap.add_argument("--competencia", action="append", help="MM/AAAA (pode repetir). Padrão: todas encontradas")
    ap.add_argument("--manter-fiscal", action="store_true", help="NÃO segregar parcelas cuja NF está nas Entradas")
    ap.add_argument("--manter-lancados", action="store_true", help="NÃO segregar parcelas já existentes nos Lançamentos")
    ap.add_argument("--recalcular", action="store_true", help="recalcular DÉBITO/CRÉDITO mesmo se já preenchidos")
    a = ap.parse_args(argv)

    entrada = Path(a.entrada)
    saida = Path(a.saida) if a.saida else entrada / "Saida_Automacao"
    base = Path(a.base) if a.base else PASTA_APP / "base"
    log_tec = pipeline.configurar_log_tecnico(PASTA_APP / "logs")
    print(f"Automação Despesas9 v{VERSAO}")
    print(f"Entrada: {entrada}\nSaída:   {saida}\n")

    def progresso(msg, frac=None):
        pct = f"[{frac * 100:5.1f}%] " if frac is not None else ""
        print(f"{pct}{msg}", flush=True)

    try:
        inv = pipeline.inventariar(entrada, progresso)
        for arq in inv.arquivos:
            print(f"   - {arq.caminho.name:<45} -> {arq.tipo:<12} {arq.motivo}")
        op = regras.Opcoes(segregar_fiscal=not a.manter_fiscal, segregar_lancados=not a.manter_lancados,
                           manter_preenchidos=not a.recalcular)
        res = pipeline.processar(inv, saida, base, RAIZ / "modelo" / "Despesas9_modelo.xlsx", a.cnpj,
                                 a.competencia, op, progresso)
    except Exception as exc:  # noqa: BLE001 - mensagem amigável + traceback no log técnico
        print("\nERRO: " + pipeline.mensagem_amigavel(exc))
        print(f"Detalhes técnicos: {log_tec}")
        return 1
    print(f"\nEmpresa: {res.empresa} ({util.formata_cnpj(res.cnpj)})")
    for c in res.competencias:
        print(f"\nCompetência {c.competencia}: {c.linhas} parcelas | importar {c.importar} (R$ {c.total_importar:,.2f}) | "
              f"segregadas {c.segregadas} (R$ {c.total_segregado:,.2f}) | batimento {'OK' if c.batimento_ok else 'DIVERGENTE'}")
        print(f"   status: OK {c.ok} | REVISAR {c.revisar} | PENDENTE {c.pendente}")
        print(f"   {c.arquivo_despesas}\n   {c.arquivo_conferencia}")
    for av in res.avisos:
        print(f"AVISO: {av}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
