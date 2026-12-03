"""Cofre das senhas consultáveis pelo Admin (decisão do usuário em 23/11/2026).

A senha fica cifrada (Fernet: AES-128-CBC + HMAC-SHA256) no banco; a chave fica num arquivo separado,
dados_sistema/chave_senhas.key, que NÃO vai para o backup do Z:. Quem copiar só o banco não lê as senhas.
O login continua sendo conferido pelo hash Argon2id; o cofre serve apenas para o Admin consultar.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken


class Cofre:
    def __init__(self, caminho_chave: Path):
        caminho_chave = Path(caminho_chave)
        if not caminho_chave.exists():
            caminho_chave.parent.mkdir(parents=True, exist_ok=True)
            caminho_chave.write_bytes(Fernet.generate_key())
        self._f = Fernet(caminho_chave.read_bytes().strip())

    def cifrar(self, senha: str) -> str:
        return self._f.encrypt(senha.encode("utf-8")).decode("ascii")

    def decifrar(self, token: Optional[str]) -> Optional[str]:
        if not token:
            return None
        try:
            return self._f.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return None  # chave trocada/perdida: a senha não pode ser exibida (o login continua funcionando)
