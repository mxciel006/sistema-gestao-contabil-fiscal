"""Redefine a senha de um usuário pelo console do PC servidor (usado pelo Redefinir_Senha.bat).

Quem tem acesso a este PC pode trocar a senha sem saber a anterior: é a forma de recuperar a senha do Admin
esquecida. Colaboradores devem pedir ao Admin, que gera uma senha temporária na tela "Gerenciar Senhas".
As sessões abertas do usuário são encerradas.
"""
from __future__ import annotations

import getpass

from . import auth, cofre, db
from .app import PASTA_APP


def main() -> int:
    caminho = PASTA_APP / "dados_sistema" / "sistema.db"
    db.inicializar(caminho, PASTA_APP / "base")
    print("REDEFINIR SENHA - SISTEMA DE GESTÃO CONTÁBIL E FISCAL")
    print(f"(mínimo de {auth.TAMANHO_MINIMO_SENHA} caracteres; o que você digitar não aparece na tela)\n")
    con = db.conectar(caminho)
    try:
        try:
            login = input("Usuário [admin]: ").strip() or "admin"
            usuario = con.execute("SELECT * FROM usuarios WHERE login = ?", (login,)).fetchone()
            if usuario is None:
                print(f"\nUsuário '{login}' não existe. Nada foi alterado.")
                return 1
            senha = getpass.getpass("Nova senha: ")
            confirmacao = getpass.getpass("Repita a nova senha: ")
        except (KeyboardInterrupt, EOFError):
            print("\nCancelado. Nada foi alterado.")
            return 1
        try:
            auth.definir_senha_usuario(con, usuario["id"], senha, confirmacao,
                                       cofre=cofre.Cofre(caminho.parent / "chave_senhas.key"))
        except auth.SenhaInvalida as exc:
            print(f"\n{exc} Nada foi alterado.")
            return 1
        con.execute("UPDATE usuarios SET ativo = 1 WHERE id = ?", (usuario["id"],))
        dep = "ADMIN" if usuario["perfil"] == auth.ADMIN else usuario["departamento"]
        auth.registrar(con, auth.SENHA_REDEFINIDA, usuario["nome"], "127.0.0.1",
                       f"senha de {login} redefinida pelo console do PC servidor", usuario_id=usuario["id"],
                       departamento=dep)
    finally:
        con.close()
    print(f"\nSenha de '{login}' redefinida. As sessões abertas desse usuário foram encerradas.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
