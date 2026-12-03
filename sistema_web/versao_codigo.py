"""Qual versão do código (commit do git) está rodando e como está a atualização automática do servidor.

Lido direto dos arquivos de .git (sem chamar o git: o usuário do serviço pode não tê-lo no PATH). O código é lido uma
vez, na subida do sistema: é a versão que está de fato em memória, mesmo que os arquivos já tenham mudado.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

TAMANHO = 12   # caracteres do commit expostos em /saude


def commit_atual(pasta: Path) -> str:
    try:
        git = pasta / ".git"
        if git.is_file():   # worktree: "gitdir: <caminho>"
            git = Path(git.read_text(encoding="utf-8").split(":", 1)[1].strip())
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head[:TAMANHO]
        ref = head.split(None, 1)[1]
        comum = git
        if (git / "commondir").exists():
            comum = git / (git / "commondir").read_text(encoding="utf-8").strip()
        if (comum / ref).exists():
            return (comum / ref).read_text(encoding="utf-8").strip()[:TAMANHO]
        for linha in (comum / "packed-refs").read_text(encoding="utf-8").splitlines():
            if linha.endswith(" " + ref):
                return linha.split()[0][:TAMANHO]
    except (OSError, IndexError):
        pass
    return ""


def atualizacao(pasta: Path) -> Optional[dict]:
    """Situação gravada por instalacao/atualizar.ps1. Só situação e commit: o detalhe fica no log do servidor."""
    try:
        e = json.loads((pasta / "logs" / "atualizacao_estado.json").read_text(encoding="utf-8-sig"))
        return {"situacao": str(e["situacao"]), "commit": str(e["commit"])[:TAMANHO]}
    except (OSError, ValueError, KeyError, TypeError):
        return None
