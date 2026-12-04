"""Sobe o sistema com o waitress.

Uso:  python -m sistema_web [--porta 8000] [--host 127.0.0.1]
Padrões lidos do ambiente ou do arquivo .env (veja .env.example).
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import os
import socket
import sys
from pathlib import Path

from waitress import serve

from . import auth, db
from .app import PASTA_APP, criar_app


def _carregar_env(arquivo: Path) -> None:
    """Lê um .env simples (CHAVE=valor) sem dependência externa; variáveis já definidas no ambiente têm prioridade."""
    if not arquivo.exists():
        return
    for linha in arquivo.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        os.environ.setdefault(chave.strip(), valor.strip().strip('"').strip("'"))


_carregar_env(PASTA_APP / ".env")
# pasta de backup automático (ex.: um compartilhamento de rede); vazio = backup desativado
DESTINO_BACKUP = os.environ.get("SGCF_BACKUP_DESTINO", "").strip()
NOME_REDE = os.environ.get("SGCF_NOME_REDE", "").strip()   # nome do servidor na rede, se houver (só para a mensagem)
# processos para DANFE, Word/Excel do Confronto e Excel dos Cálculos (ver sistema_web/trabalhos.py)
PROCESSOS_TRABALHOS = 2


def _porta_livre(host: str, porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, porta))
            return True
        except OSError:
            return False


def _ips_locais() -> list:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def _configurar_log(pasta) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    h = logging.FileHandler(pasta / f"servidor_{dt.datetime.now():%Y%m}.log", encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    for nome in ("sistema_web", "despesas_auto", "waitress"):
        lg = logging.getLogger(nome)
        lg.addHandler(h)
        lg.setLevel(logging.INFO)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Sistema de Gestão Contábil e Fiscal - servidor da intranet")
    ap.add_argument("--porta", type=int, default=int(os.environ.get("SGCF_PORTA", "8000")), help="porta HTTP (padrão 8000)")
    ap.add_argument("--host", default=os.environ.get("SGCF_HOST", "127.0.0.1"), help="0.0.0.0 = aceita os outros PCs da rede")
    ap.add_argument("--dados", default=os.environ.get("SGCF_DADOS") or None, help="pasta do banco e dos logs (padrão: dados_sistema)")
    ap.add_argument("--base", default=os.environ.get("SGCF_BASE") or None, help="pasta da base de conhecimento (padrão: base)")
    ap.add_argument("--backup", default=DESTINO_BACKUP or "nenhum",
                    help='pasta de backup automático; "nenhum" desativa')
    a = ap.parse_args(argv)

    if not _porta_livre(a.host, a.porta):
        print(f"A porta {a.porta} já está em uso: o sistema provavelmente já está aberto em outra janela.")
        return 1
    destino_backup = None if a.backup.strip().lower() == "nenhum" else Path(a.backup)
    app = criar_app(pasta_dados=a.dados, pasta_base=a.base, destino_backup=destino_backup,
                    trabalhos_processos=PROCESSOS_TRABALHOS)
    execucoes_srv = app.extensions["execucoes"]
    backup_srv = app.extensions["backup"]
    _configurar_log(app.config["PASTA_DADOS"] / "logs")
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        configurado = auth.existe_admin(con)
    finally:
        con.close()

    print("=" * 70)
    print("  SISTEMA DE GESTÃO CONTÁBIL E FISCAL - em execução (feche esta janela para desligar)")
    print("=" * 70)
    porta = "" if a.porta == 80 else f":{a.porta}"
    print(f"  Neste PC:        http://localhost{porta}")
    if NOME_REDE:
        print(f"  Outros PCs:      http://{NOME_REDE}{porta}")
    for ip in _ips_locais():
        print(f"                   http://{ip}{porta}")
    print(f"  Dados e logs:    {app.config['PASTA_DADOS']}")
    print(f"  Base:            {app.config['PASTA_BASE']}")
    print(f"  Backup:          {destino_backup or 'desativado'}")
    if not configurado:
        print(f"\n  PRIMEIRO USO: abra http://localhost{porta} NESTE PC para criar o Administrador.")
    print("=" * 70)
    sys.stdout.flush()
    backup_srv.iniciar_agendamento()
    trabalhos_srv = app.extensions["trabalhos"]
    trabalhos_srv.aquecer()   # processos dos lotes pesados (DANFE, Confronto, Excel) já prontos no 1º uso
    try:
        serve(app, host=a.host, port=a.porta, threads=8, ident=None)
    except OSError as exc:
        print(f"\nNão foi possível abrir a porta {a.porta}: {exc}\n"
              f"O sistema já está aberto em outra janela? Use --porta para escolher outra.")
        return 1
    finally:
        backup_srv.parar()
        execucoes_srv.desligar()
        trabalhos_srv.desligar()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
