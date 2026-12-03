"""Comprovantes nas etapas das tarefas (30/11/2026, pedido do usuário: prioridade nº 1 = falta de comprovante).

Regras (decisões do usuário):
- Opcionais: a etapa conclui com ou sem comprovante.
- Guardados por 1 mês (DIAS_GUARDA) a partir do envio; depois o arquivo é apagado e a linha fica no histórico
  como "expirado" (nome, tamanho, quem enviou e quando continuam visíveis).
- Tipos aceitos: PDF, XML, imagens, recibo (.rec/.txt) e .zip; até 15 MB cada.
- Envia/remove: quem pode marcar as etapas (responsável da carteira ou Admin), com a tarefa aberta. Vê/baixa: quem
  pode ver a tarefa. Tarefa sem etapas recebe o comprovante na própria tarefa (etapa_id vazio).
- Arquivos em dados_sistema/comprovantes/<tarefa>/; SHA-256 evita o mesmo arquivo duas vezes na mesma etapa.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from . import db

DIAS_GUARDA = 31
LIMITE = 15 * 1024 * 1024
EXTENSOES = {".pdf", ".xml", ".png", ".jpg", ".jpeg", ".rec", ".txt", ".zip"}


class ErroComprovante(ValueError):
    pass


def _nome_seguro(nome: str) -> str:
    return re.sub(r"[^\w.\- ()]", "_", Path(nome or "").name)[:120] or "arquivo"


def enviar(con: sqlite3.Connection, pasta: Path, tarefa_id: int, etapa_id: Optional[int], arquivos, quem: str,
           agora: Optional[dt.datetime] = None) -> int:
    """arquivos = [(nome, bytes)]. Devolve quantos foram guardados (repetidos são ignorados)."""
    agora = agora or dt.datetime.now()
    agora_txt = db.agora_txt(agora)
    expira = db.agora_txt(agora + dt.timedelta(days=DIAS_GUARDA))
    arquivos = [(n, c) for n, c in arquivos if n]
    if not arquivos:
        raise ErroComprovante("Escolha o arquivo do comprovante.")
    for nome, conteudo in arquivos:
        if Path(nome).suffix.lower() not in EXTENSOES:
            raise ErroComprovante(f"{_nome_seguro(nome)}: tipo não aceito (use PDF, XML, imagem, .rec, .txt ou .zip).")
        if len(conteudo) > LIMITE:
            raise ErroComprovante(f"{_nome_seguro(nome)}: maior que 15 MB.")
        if not conteudo:
            raise ErroComprovante(f"{_nome_seguro(nome)}: arquivo vazio.")
    n = 0
    destino = pasta / str(tarefa_id)
    destino.mkdir(parents=True, exist_ok=True)
    for nome, conteudo in arquivos:
        sha = hashlib.sha256(conteudo).hexdigest()
        if con.execute("SELECT 1 FROM comprovantes WHERE tarefa_id = ? AND COALESCE(etapa_id, 0) = ? AND sha = ? "
                       "AND removido_em IS NULL AND expirado_em IS NULL", (tarefa_id, etapa_id or 0, sha)).fetchone():
            continue
        seguro = _nome_seguro(nome)
        rel = f"{tarefa_id}/{uuid.uuid4().hex}{Path(seguro).suffix.lower()}"
        (pasta / rel).write_bytes(conteudo)
        con.execute("INSERT INTO comprovantes (tarefa_id, etapa_id, nome, caminho, tamanho, sha, enviado_por, enviado_em, "
                    "expira_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (tarefa_id, etapa_id, seguro, rel, len(conteudo), sha, quem, agora_txt, expira))
        n += 1
    return n


def da_tarefa(con: sqlite3.Connection, tarefa_id: int) -> Dict[Optional[int], List[Dict]]:
    """etapa_id (ou None = da tarefa) -> comprovantes, os mais novos primeiro."""
    saida: Dict[Optional[int], List[Dict]] = {}
    for r in con.execute("SELECT * FROM comprovantes WHERE tarefa_id = ? AND removido_em IS NULL ORDER BY id DESC",
                         (tarefa_id,)):
        saida.setdefault(r["etapa_id"], []).append(dict(r))
    return saida


def contagem(con: sqlite3.Connection, ids: List[int]) -> Dict[int, int]:
    """tarefa_id -> nº de comprovantes disponíveis (para as listas)."""
    if not ids:
        return {}
    saida: Dict[int, int] = {}
    for i in range(0, len(ids), 500):
        parte = ids[i:i + 500]
        for r in con.execute(f"SELECT tarefa_id, COUNT(*) n FROM comprovantes WHERE removido_em IS NULL AND expirado_em "
                             f"IS NULL AND tarefa_id IN ({','.join('?' * len(parte))}) GROUP BY tarefa_id", parte):
            saida[r["tarefa_id"]] = r["n"]
    return saida


def um(con: sqlite3.Connection, cid: int):
    return con.execute("SELECT * FROM comprovantes WHERE id = ?", (cid,)).fetchone()


def remover(con: sqlite3.Connection, pasta: Path, cid: int, quem: str, agora: Optional[dt.datetime] = None) -> None:
    c = um(con, cid)
    if c is None or c["removido_em"]:
        raise ErroComprovante("Comprovante não encontrado.")
    _apagar_arquivo(pasta, c["caminho"])
    con.execute("UPDATE comprovantes SET removido_em = ?, removido_por = ? WHERE id = ?", (db.agora_txt(agora), quem, cid))


def _apagar_arquivo(pasta: Path, rel: str) -> None:
    alvo = (pasta / rel).resolve()
    if pasta.resolve() in alvo.parents and alvo.exists():
        alvo.unlink()


def expurgar(con: sqlite3.Connection, pasta: Path, agora: Optional[dt.datetime] = None) -> int:
    """Apaga os arquivos com mais de 1 mês; a linha fica como 'expirado' no histórico."""
    agora_txt = db.agora_txt(agora)
    vencidos = con.execute("SELECT id, caminho FROM comprovantes WHERE expira_em <= ? AND expirado_em IS NULL AND "
                           "removido_em IS NULL", (agora_txt,)).fetchall()
    for c in vencidos:
        _apagar_arquivo(pasta, c["caminho"])
        con.execute("UPDATE comprovantes SET expirado_em = ? WHERE id = ?", (agora_txt, c["id"]))
    return len(vencidos)


def caminho(pasta: Path, c) -> Optional[Path]:
    """Arquivo no disco (None se expirado/removido ou fora da pasta)."""
    if c is None or c["removido_em"] or c["expirado_em"]:
        return None
    alvo = (pasta / c["caminho"]).resolve()
    return alvo if pasta.resolve() in alvo.parents and alvo.exists() else None
