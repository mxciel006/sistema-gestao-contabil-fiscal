"""Foto de perfil (30/11/2026, pedido do usuário).

Regras: só as duas imagens da marca (ícone e logotipo completo, em static/); sem upload próprio. Padrão = iniciais
do nome. Cada pessoa troca a própria foto em "Meu perfil" (com prévia e botão Salvar) e pode voltar às iniciais;
o Admin troca ou remove a foto de qualquer usuário em Gerenciar Senhas. A escolha fica no banco (usuarios.foto),
vale em qualquer PC e aparece para os colegas no menu, na barra superior e no Chat. Cada troca vai ao log.
"""
from __future__ import annotations

import sqlite3
from typing import Dict, Optional

FOTOS: Dict[str, Dict[str, str]] = {
    "ICONE": {"arquivo": "foto_icone.png", "nome": "Ícone Sistema"},
    "LOGO": {"arquivo": "foto_logo.png", "nome": "Logotipo completo"},
}


class ErroFoto(ValueError):
    pass


def validar(codigo: Optional[str]) -> Optional[str]:
    """'' ou None = voltar às iniciais; senão, um dos códigos de FOTOS."""
    codigo = (codigo or "").strip().upper()
    if not codigo:
        return None
    if codigo not in FOTOS:
        raise ErroFoto("Escolha uma das imagens disponíveis.")
    return codigo


def salvar(con: sqlite3.Connection, uid: int, codigo: Optional[str]) -> Optional[str]:
    codigo = validar(codigo)
    con.execute("UPDATE usuarios SET foto = ? WHERE id = ?", (codigo, uid))
    return codigo


def nome(codigo: Optional[str]) -> str:
    return FOTOS[codigo]["nome"] if codigo in FOTOS else "Iniciais do nome"


def arquivo(codigo: Optional[str]) -> Optional[str]:
    return FOTOS[codigo]["arquivo"] if codigo in FOTOS else None
