"""Carga dos POPs de demonstração na Central de Ajuda: python -m sistema_web.pops_carga [--dados pasta]

Idempotente: inclui só os códigos que ainda não existem (nunca sobrescreve POP editado pela tela).
"""
from __future__ import annotations

import argparse
from pathlib import Path

from . import db, pops
from .pops_iniciais import POPS

PASTA = Path(__file__).resolve().parents[1]


def carregar(caminho_db: Path, pasta_base: Path) -> dict:
    db.inicializar(caminho_db, pasta_base)
    con = db.conectar(caminho_db)
    try:
        return pops.carregar_iniciais(con, POPS, "carga inicial (POPs)")
    finally:
        con.close()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Carga dos POPs de demonstração")
    ap.add_argument("--dados", default=str(PASTA / "dados_sistema"))
    a = ap.parse_args(argv)
    r = carregar(Path(a.dados) / "sistema.db", PASTA / "base")
    print(f"POPs incluídos: {r['novos']} · já existentes: {r['existentes']}")


if __name__ == "__main__":
    main()
