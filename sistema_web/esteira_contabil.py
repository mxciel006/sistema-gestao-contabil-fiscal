"""Instala a esteira do Contábil no banco (25/11/2026). Idempotente: não mexe em modelos que já existem.

Uso (no PC servidor, depois do Reiniciar_Sistema.bat):
    python -m sistema_web.esteira_contabil [--dados pasta]
Cadastra "Fechamento mensal – Real/Presumido" (15 etapas) e "Fechamento mensal – Simples Nacional" (13 etapas),
ativos e com revisão opcional, e as anuais IBGE, DEFIS, VAF, EBEF, ECD e ECF INATIVAS (mês e regimes a definir pelos
coordenadores em Obrigações). As tarefas da competência em trabalho são geradas pelo próprio sistema.
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

from . import auth, db, etapas
from .app import PASTA_APP


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Instala a esteira do Contábil")
    ap.add_argument("--dados", default=str(PASTA_APP / "dados_sistema"))
    a = ap.parse_args(argv)
    caminho = Path(a.dados) / "sistema.db"
    if caminho.exists():
        copia = caminho.with_name(f"sistema_antes_esteira_{db.agora_txt().replace(':', '').replace('-', '').replace(' ', '_')[:15]}.db")
        con = db.conectar(caminho)
        con.execute(f"VACUUM INTO '{copia}'")
        con.close()
        print(f"Cópia de segurança: {copia}")
    db.inicializar(caminho, PASTA_APP / "base")
    con = db.conectar(caminho)
    try:
        con.execute("BEGIN IMMEDIATE")
        r = etapas.instalar_esteira_contabil(con, "Sistema (instalação)")
        con.execute("COMMIT")
        auth.registrar(con, auth.OBRIGACAO, "Sistema (instalação)", "127.0.0.1",
                       f"Esteira do Contábil: criados {', '.join(r['criados']) or 'nenhum'}", departamento="CONTABIL")
        print("Criados:", ", ".join(r["criados"]) or "nenhum")
        print("Já existiam:", ", ".join(r["existentes"]) or "nenhum")
        sem = con.execute("SELECT COUNT(*) FROM empresas e WHERE ativa = 1 AND setor_contabil = 1 AND regime IN "
                          "('REAL', 'PRESUMIDO', 'SIMPLES') AND NOT EXISTS (SELECT 1 FROM carteira c WHERE "
                          "c.empresa = e.cnpj AND c.departamento = 'CONTABIL')").fetchone()[0]
        print(f"Empresas na esteira sem responsável no Contábil (carteira): {sem}")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
