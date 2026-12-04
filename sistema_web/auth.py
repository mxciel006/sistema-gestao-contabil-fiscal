"""Usuários individuais (hash Argon2id), bloqueio por tentativas e registro de acessos/atividades.

O login é sempre conferido pelo hash Argon2id. Por decisão do usuário (23/11/2026) o Admin também pode CONSULTAR a
senha atual: uma cópia cifrada fica em usuarios.senha_cifrada (ver cofre.py) e cada consulta é registrada no log.
"""
from __future__ import annotations

import datetime as dt
import re
import secrets
import socket
import sqlite3
import threading
from pathlib import Path
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from . import db

_hasher = PasswordHasher()  # Argon2id com os parâmetros recomendados pela biblioteca

TAMANHO_MINIMO_SENHA = 8
MAX_FALHAS = 5
BLOQUEIO = dt.timedelta(minutes=15)

# eventos do log de acessos
LOGIN_OK = "LOGIN_OK"
LOGIN_FALHA = "LOGIN_FALHA"
LOGIN_BLOQUEADO = "LOGIN_BLOQUEADO"
LOGOUT = "LOGOUT"
SESSAO_EXPIRADA = "SESSAO_EXPIRADA"
SENHA_DEFINIDA = "SENHA_DEFINIDA"
SENHA_ALTERADA = "SENHA_ALTERADA"
SENHA_REDEFINIDA = "SENHA_REDEFINIDA"
ACESSOU_ABA = "ACESSOU_ABA"
ACESSO_NEGADO = "ACESSO_NEGADO"
ROTINA = "ROTINA"
GANCHO = "GANCHO"
USUARIO = "USUARIO"
EMPRESA = "EMPRESA"
TAREFA = "TAREFA"
DESPESAS = "DESPESAS"
OBRIGACAO = "OBRIGACAO"
SENHA_VISUALIZADA = "SENHA_VISUALIZADA"
CHAT_SUPERVISAO = "CHAT_SUPERVISAO"
ANALISE = "ANALISE"            # aba Análise (04/12/2026): importações, desfazer, natureza, banco
ROTULOS = {
    LOGIN_OK: "Entrou", LOGIN_FALHA: "Senha incorreta", LOGIN_BLOQUEADO: "Bloqueado", LOGOUT: "Saiu",
    SESSAO_EXPIRADA: "Sessão expirada", SENHA_DEFINIDA: "Senha definida", SENHA_ALTERADA: "Senha alterada",
    SENHA_REDEFINIDA: "Senha redefinida", ACESSOU_ABA: "Acessou aba", ACESSO_NEGADO: "Acesso negado",
    ROTINA: "Rotina", GANCHO: "Ferramenta", USUARIO: "Usuário", SENHA_VISUALIZADA: "Senha consultada", CHAT_SUPERVISAO: "Supervisão do chat",
    "EMPRESA": "Empresas/carteira", "OBRIGACAO": "Obrigação", "TAREFA": "Tarefa", "DESPESAS": "Conciliação de Despesas", ANALISE: "Análise",
}
EVENTOS = tuple(ROTULOS)
EVENTOS_CRITICOS = (LOGIN_BLOQUEADO, ACESSO_NEGADO, SENHA_REDEFINIDA)

ADMIN = "ADMIN"
COLABORADOR = "COLABORADOR"
_HASH_FICTICIO = _hasher.hash("usuario-inexistente")  # mantém o tempo de resposta igual para login inexistente


class SenhaInvalida(ValueError):
    pass


# ---------------------------------------------------------------------------- senha e usuários
def existe_admin(con: sqlite3.Connection) -> bool:
    return con.execute("SELECT 1 FROM usuarios WHERE perfil = ? AND ativo = 1", (ADMIN,)).fetchone() is not None


def validar_nova_senha(senha: str, confirmacao: str) -> None:
    if senha != confirmacao:
        raise SenhaInvalida("A confirmação não confere com a senha.")
    if len(senha) < TAMANHO_MINIMO_SENHA:
        raise SenhaInvalida(f"A senha precisa ter pelo menos {TAMANHO_MINIMO_SENHA} caracteres.")
    if senha.strip() != senha:
        raise SenhaInvalida("A senha não pode começar nem terminar com espaço.")


_ALFABETO = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"  # sem 0/O, 1/l/I


def gerar_senha_temporaria() -> str:
    """Ex.: 'Kx7m-Pq4r-Tz': 10 caracteres aleatórios sem letras ambíguas."""
    s = "".join(secrets.choice(_ALFABETO) for _ in range(10))
    return f"{s[:4]}-{s[4:8]}-{s[8:]}"


_LOGIN = re.compile(r"^[a-z0-9][a-z0-9._-]{1,29}$")


def normalizar_login(login: str) -> str:
    login = (login or "").strip().lower()
    if not _LOGIN.match(login):
        raise ValueError("Usuário inválido: use de 2 a 30 letras minúsculas, números, ponto, hífen ou sublinhado.")
    return login


def hash_senha(senha: str) -> str:
    return _hasher.hash(senha)


def definir_senha_usuario(con: sqlite3.Connection, uid: int, senha: str, confirmacao: str,
                          trocar: bool = False, cofre=None) -> None:
    """Grava o hash (e a cópia cifrada, se houver cofre) e incrementa a versão: sessões abertas deixam de valer."""
    validar_nova_senha(senha, confirmacao)
    cifrada = cofre.cifrar(senha) if cofre is not None else None
    con.execute("UPDATE usuarios SET senha_hash = ?, senha_cifrada = ?, senha_versao = senha_versao + 1, "
                "trocar_senha = ? WHERE id = ?", (_hasher.hash(senha), cifrada, 1 if trocar else 0, uid))


def autenticar(con: sqlite3.Connection, login: str, senha: str, cofre=None) -> Optional[sqlite3.Row]:
    usuario = con.execute("SELECT * FROM usuarios WHERE login = ? AND ativo = 1", ((login or "").strip(),)).fetchone()
    guardado = usuario["senha_hash"] if usuario else _HASH_FICTICIO
    try:
        _hasher.verify(guardado, senha or "")
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return None
    if usuario is None:
        return None
    if _hasher.check_needs_rehash(guardado):  # parâmetros da biblioteca evoluíram: atualiza o hash
        con.execute("UPDATE usuarios SET senha_hash = ? WHERE id = ?", (_hasher.hash(senha), usuario["id"]))
    if cofre is not None and cofre.decifrar(usuario["senha_cifrada"]) != senha:
        # senha definida antes do cofre (ou cofre recriado): guarda a cópia consultável no primeiro login correto
        con.execute("UPDATE usuarios SET senha_cifrada = ? WHERE id = ?", (cofre.cifrar(senha), usuario["id"]))
    return usuario


def conferir_senha_usuario(con: sqlite3.Connection, uid: int, senha: str) -> bool:
    lin = con.execute("SELECT senha_hash FROM usuarios WHERE id = ?", (uid,)).fetchone()
    if not lin or not senha:
        return False
    try:
        return _hasher.verify(lin["senha_hash"], senha)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


# ---------------------------------------------------------------------------- bloqueio por tentativas
def bloqueado_ate(con: sqlite3.Connection, ip: str, agora: dt.datetime) -> Optional[dt.datetime]:
    """Bloqueia o IP por 15 min após 5 falhas seguidas (falhas anteriores ao último login OK não contam)."""
    inicio = agora - BLOQUEIO
    ultimo_ok = con.execute("SELECT MAX(data_hora) m FROM acessos WHERE ip = ? AND evento = ?",
                            (ip, LOGIN_OK)).fetchone()["m"]
    desde = max(db.agora_txt(inicio), ultimo_ok or "")
    falhas = con.execute("SELECT data_hora FROM acessos WHERE ip = ? AND evento = ? AND data_hora > ? "
                         "ORDER BY data_hora DESC", (ip, LOGIN_FALHA, desde)).fetchall()
    if len(falhas) < MAX_FALHAS:
        return None
    fim = dt.datetime.strptime(falhas[0]["data_hora"], "%Y-%m-%d %H:%M:%S") + BLOQUEIO
    return fim if fim > agora else None


# ---------------------------------------------------------------------------- nome declarado
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]")


def normalizar_nome(nome: str) -> str:
    nome = " ".join(_CONTROLE.sub("", nome or "").split())
    if not 2 <= len(nome) <= 60:
        raise ValueError("Informe seu nome (de 2 a 60 caracteres).")
    return nome


# ---------------------------------------------------------------------------- log de acessos
def registrar(con: sqlite3.Connection, evento: str, nome: Optional[str], ip: Optional[str],
              detalhe: str = "", agora: Optional[dt.datetime] = None, usuario_id: Optional[int] = None,
              departamento: Optional[str] = None) -> int:
    cur = con.execute("INSERT INTO acessos (data_hora, evento, nome, ip, detalhe, usuario_id, departamento) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (db.agora_txt(agora), evento, nome, ip, detalhe, usuario_id, departamento))
    return cur.lastrowid


def resolver_maquina_em_segundo_plano(caminho_db: Path, id_acesso: int, ip: str) -> None:
    """Preenche o nome do computador sem atrasar o login (a consulta reversa pode demorar na rede)."""
    def tarefa():
        try:
            if ip in ("127.0.0.1", "::1"):
                nome = socket.gethostname() + " (servidor)"
            else:
                nome = socket.gethostbyaddr(ip)[0]
        except OSError:
            nome = "(não identificado)"
        try:
            con = db.conectar(caminho_db)
            try:
                con.execute("UPDATE acessos SET maquina = ? WHERE id = ?", (nome, id_acesso))
            finally:
                con.close()
        except sqlite3.Error:
            pass
    threading.Thread(target=tarefa, daemon=True, name="resolver-maquina").start()
