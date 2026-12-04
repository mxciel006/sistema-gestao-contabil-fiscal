"""Gestão Contábil e Fiscal: departamentos, usuários, ganchos e notificações.

Regras:
- Colaborador vê só o próprio departamento; Admin vê todos.
- Rotinas internas do setor (sem empresa) foram retiradas em 02/12/2026: o trabalho fica nas tarefas das empresas.
- Gancho = link externo (http/https) ou módulo interno registrado em MODULOS.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Optional
from urllib.parse import urlsplit

from . import auth, db

# módulos internos que podem ser anexados como gancho: código -> (nome, departamento, endpoint de entrada)
MODULOS = {"despesas": ("Conciliação de Despesas", "CONTABIL", "despesas")}
# módulos visíveis e acessíveis só para o Admin (25/11/2026, pedido do usuário): card, menu e rotas
MODULOS_SO_ADMIN = {"despesas"}


class ErroGestao(ValueError):
    pass


# ---------------------------------------------------------------------------- departamentos
def departamentos(con: sqlite3.Connection) -> list:
    return con.execute("SELECT * FROM departamentos ORDER BY ordem").fetchall()


def departamento(con: sqlite3.Connection, codigo: str) -> Optional[sqlite3.Row]:
    return con.execute("SELECT * FROM departamentos WHERE codigo = ?", (codigo,)).fetchone()


def rotulo_usuario(nome: Optional[str], dep_nome: Optional[str]) -> str:
    return f"{nome} ({dep_nome})" if dep_nome else (nome or "")


# ---------------------------------------------------------------------------- usuários
def usuarios(con: sqlite3.Connection, excluidos: bool = False) -> list:
    """Usuários da tela Gerenciar Senhas (sem os excluídos) ou, com excluidos=True, a lista de excluídos."""
    return con.execute(
        "SELECT u.*, d.nome dep_nome, d.sigla dep_sigla, "
        "(SELECT MAX(data_hora) FROM acessos a WHERE a.usuario_id = u.id AND a.evento = 'LOGIN_OK') ultimo_login "
        "FROM usuarios u LEFT JOIN departamentos d ON d.codigo = u.departamento "
        + ("WHERE u.excluido_em IS NOT NULL ORDER BY u.excluido_em DESC" if excluidos else
           "WHERE u.excluido_em IS NULL ORDER BY u.ativo DESC, u.perfil, d.ordem, u.nome COLLATE NOCASE")).fetchall()


# ---------------------------------------------------------------------------- desativação e exclusão (25/11/2026)
DIAS_RESTAURAR = 20          # decisão do usuário: excluído pode ser restaurado por 20 dias; depois é expurgado
MARCA_EXCLUIDO = " (conta excluída)"


def vinculos(con: sqlite3.Connection, uid: int) -> dict:
    """O que fica sem responsável se o usuário for desativado ou excluído."""
    from . import tarefas
    abertas = ",".join("?" * len(tarefas.ABERTAS))

    def um(sql, *a):
        return con.execute(sql, a).fetchone()[0]
    return {
        "empresas": um("SELECT COUNT(*) FROM carteira WHERE usuario_id = ?", uid),
        "tarefas": um(f"SELECT COUNT(*) FROM tarefas WHERE responsavel_id = ? AND status IN ({abertas})",
                      uid, *tarefas.ABERTAS),
        "revisoes": um(f"SELECT COUNT(*) FROM tarefas WHERE revisor_id = ? AND status IN ({abertas})",
                       uid, *tarefas.ABERTAS),
    }


def liberar_vinculos(con: sqlite3.Connection, uid: int, quem: str, agora: Optional[dt.datetime] = None) -> dict:
    """Empresas da carteira, tarefas abertas (inclusive em revisão), e revisões do usuário ficam
    sem responsável. Tarefas concluídas, etapas marcadas e todo o histórico ficam intactos. Não abre transação:
    quem chama faz BEGIN/COMMIT para tudo ser aplicado junto."""
    from . import tarefas
    resumo = vinculos(con, uid)
    agora_txt = db.agora_txt(agora)
    u = con.execute("SELECT nome FROM usuarios WHERE id = ?", (uid,)).fetchone()
    for c in con.execute("SELECT empresa, departamento FROM carteira WHERE usuario_id = ?", (uid,)).fetchall():
        con.execute("DELETE FROM carteira WHERE empresa = ? AND departamento = ?", (c["empresa"], c["departamento"]))
        con.execute("INSERT INTO carteira_historico (data_hora, empresa, departamento, de_usuario, para_usuario, por) "
                    "VALUES (?, ?, ?, ?, NULL, ?)", (agora_txt, c["empresa"], c["departamento"], u["nome"], quem))
        tarefas.seguir_carteira(con, c["empresa"], c["departamento"], None, quem, agora)
    abertas = ",".join("?" * len(tarefas.ABERTAS))
    for t in con.execute(f"SELECT id FROM tarefas WHERE responsavel_id = ? AND status IN ({abertas})",
                         (uid, *tarefas.ABERTAS)).fetchall():          # as que não vinham da carteira
        con.execute("UPDATE tarefas SET responsavel_id = NULL, atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                    (agora_txt, quem, t["id"]))
        tarefas._evento(con, t["id"], quem, "RESPONSAVEL", f"sem responsável ({u['nome']} saiu)", agora)
    for t in con.execute(f"SELECT id FROM tarefas WHERE revisor_id = ? AND status IN ({abertas})",
                         (uid, *tarefas.ABERTAS)).fetchall():          # revisão volta para a fila do setor
        con.execute("UPDATE tarefas SET revisor_id = NULL, atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                    (agora_txt, quem, t["id"]))
        tarefas._evento(con, t["id"], quem, "REVISOR", f"volta para a fila de revisão ({u['nome']} saiu)", agora)
    return resumo


def descrever_vinculos(v: dict) -> str:
    return (f"{v['empresas']} empresa(s) da carteira, {v['tarefas']} tarefa(s) aberta(s) e "
            f"{v['revisoes']} revisão(ões)")


def checar_saida(con, alvo, quem_id: int, acao: str) -> None:
    """Travas: não sai a própria conta nem o último Admin ativo."""
    if alvo is None:
        raise ErroGestao("Usuário não encontrado.")
    if alvo["id"] == quem_id:
        raise ErroGestao(f"Você não pode {acao} a própria conta.")
    if alvo["perfil"] == auth.ADMIN and alvo["ativo"] and _admins_ativos(con, alvo["id"]) == 0:
        raise ErroGestao(f"Não é possível {acao} o último Admin ativo: o sistema ficaria sem administrador.")


def excluir_usuario(con: sqlite3.Connection, uid: int, quem, agora: dt.datetime) -> dict:
    """Exclusão lógica: some das listas, não entra mais, vínculos liberados; restaurável por DIAS_RESTAURAR dias."""
    alvo = con.execute("SELECT * FROM usuarios WHERE id = ? AND excluido_em IS NULL", (uid,)).fetchone()
    checar_saida(con, alvo, quem["id"], "excluir")
    con.execute("BEGIN IMMEDIATE")
    try:
        resumo = liberar_vinculos(con, uid, quem["nome"], agora)
        con.execute("UPDATE usuarios SET ativo = 0, excluido_em = ?, excluido_por = ?, senha_cifrada = NULL, "
                    "coordenador = 0, senha_versao = senha_versao + 1 WHERE id = ?",
                    (db.agora_txt(agora), quem["nome"], uid))      # senha_versao: derruba a sessão aberta
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return resumo


def restaurar_ate(u) -> Optional[dt.datetime]:
    if u is None or not u["excluido_em"] or u["expurgado_em"]:
        return None
    return dt.datetime.strptime(u["excluido_em"], "%Y-%m-%d %H:%M:%S") + dt.timedelta(days=DIAS_RESTAURAR)


def restaurar_usuario(con: sqlite3.Connection, uid: int, agora: dt.datetime):
    """Volta como ativo, com a mesma senha. Os vínculos liberados NÃO voltam (atribuir de novo pela carteira)."""
    u = con.execute("SELECT * FROM usuarios WHERE id = ?", (uid,)).fetchone()
    limite = restaurar_ate(u)
    if limite is None or agora > limite:
        raise ErroGestao("Este usuário não pode mais ser restaurado (prazo de 20 dias encerrado).")
    con.execute("UPDATE usuarios SET ativo = 1, excluido_em = NULL, excluido_por = NULL WHERE id = ?", (uid,))
    return u


def expurgar_excluidos(con: sqlite3.Connection, agora: dt.datetime) -> int:
    """Passados 20 dias: exclusão permanente. O registro fica só como nome para o histórico (tarefas concluídas,
    etapas e logs continuam mostrando quem fez); login liberado para reuso, credenciais e notificações apagadas."""
    limite = db.agora_txt(agora - dt.timedelta(days=DIAS_RESTAURAR))
    alvos = con.execute("SELECT id FROM usuarios WHERE excluido_em IS NOT NULL AND expurgado_em IS NULL "
                        "AND excluido_em <= ?", (limite,)).fetchall()
    for a in alvos:
        con.execute("UPDATE usuarios SET login = ?, senha_hash = '!', senha_cifrada = NULL, expurgado_em = ? "
                    "WHERE id = ?", (f"#excluido-{a['id']}", db.agora_txt(agora), a["id"]))
        con.execute("DELETE FROM notificacoes_lidas WHERE usuario_id = ?", (a["id"],))
    return len(alvos)


def nomes_excluidos(con: sqlite3.Connection) -> set:
    """Nomes de contas excluídas que nenhum usuário atual usa (para marcar '(conta excluída)' no histórico)."""
    ex = {r["nome"] for r in con.execute("SELECT nome FROM usuarios WHERE excluido_em IS NOT NULL")}
    if not ex:
        return set()
    return ex - {r["nome"] for r in con.execute("SELECT nome FROM usuarios WHERE excluido_em IS NULL")}


def _validar_perfil(con, perfil: str, departamento_: str) -> Optional[str]:
    if perfil not in (auth.ADMIN, auth.COLABORADOR):
        raise ErroGestao("Perfil inválido.")
    if perfil == auth.COLABORADOR:
        if not departamento(con, departamento_):
            raise ErroGestao("Escolha o departamento do colaborador.")
        return departamento_
    return departamento_ if departamento(con, departamento_) else None


def criar_usuario(con: sqlite3.Connection, login: str, nome: str, perfil: str, departamento_: str,
                  senha: Optional[str] = None, agora: Optional[dt.datetime] = None, cofre=None) -> tuple:
    """Cria o usuário. Sem senha informada, gera uma temporária (troca obrigatória). Devolve (id, senha_temporaria)."""
    try:
        login = auth.normalizar_login(login)
        nome = auth.normalizar_nome(nome)
    except ValueError as exc:
        raise ErroGestao(str(exc)) from exc
    dep = _validar_perfil(con, perfil, departamento_)
    temporaria = None
    if senha is None:
        senha = temporaria = auth.gerar_senha_temporaria()
    existe = con.execute("SELECT * FROM usuarios WHERE login = ?", (login,)).fetchone()
    if existe is not None and existe["excluido_em"]:
        limite = restaurar_ate(existe)
        raise ErroGestao(f"O login '{login}' é de um usuário excluído, que ainda pode ser restaurado"
                         + (f" até {limite:%d/%m/%Y}" if limite else "") + ". Use outro login ou aguarde o prazo.")
    if existe is not None:
        raise ErroGestao(f"Já existe o usuário '{login}'.")
    cifrada = cofre.cifrar(senha) if cofre is not None else None
    cur = con.execute("INSERT INTO usuarios (login, nome, perfil, departamento, senha_hash, senha_cifrada, trocar_senha, "
                      "criado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      (login, nome, perfil, dep, auth.hash_senha(senha), cifrada, 1 if temporaria else 0,
                       db.agora_txt(agora)))
    return cur.lastrowid, temporaria


def _admins_ativos(con, exceto: int) -> int:
    return con.execute("SELECT COUNT(*) n FROM usuarios WHERE perfil = ? AND ativo = 1 AND id <> ?",
                       (auth.ADMIN, exceto)).fetchone()["n"]


def alterar_usuario(con: sqlite3.Connection, uid: int, nome: str, perfil: str, departamento_: str,
                    ativo: bool) -> sqlite3.Row:
    atual = con.execute("SELECT * FROM usuarios WHERE id = ?", (uid,)).fetchone()
    if atual is None:
        raise ErroGestao("Usuário não encontrado.")
    try:
        nome = auth.normalizar_nome(nome)
    except ValueError as exc:
        raise ErroGestao(str(exc)) from exc
    dep = _validar_perfil(con, perfil, departamento_)
    if atual["perfil"] == auth.ADMIN and (perfil != auth.ADMIN or not ativo) and _admins_ativos(con, uid) == 0:
        raise ErroGestao("Não é possível tirar o último Admin ativo: o sistema ficaria sem administrador.")
    mudou_acesso = perfil != atual["perfil"] or dep != atual["departamento"] or bool(ativo) != bool(atual["ativo"])
    con.execute("UPDATE usuarios SET nome = ?, perfil = ?, departamento = ?, ativo = ?, "
                "senha_versao = senha_versao + ? WHERE id = ?",
                (nome, perfil, dep, 1 if ativo else 0, 1 if mudou_acesso else 0, uid))  # mudou acesso: derruba sessão
    return atual


def redefinir_senha(con: sqlite3.Connection, uid: int, cofre=None) -> str:
    temporaria = auth.gerar_senha_temporaria()
    auth.definir_senha_usuario(con, uid, temporaria, temporaria, trocar=True, cofre=cofre)
    return temporaria


# ---------------------------------------------------------------------------- ganchos
def ganchos(con: sqlite3.Connection, departamento_: Optional[str] = None, so_ativos: bool = True,
            admin: bool = True) -> list:
    sql = "SELECT * FROM ganchos WHERE 1 = 1"
    args: list = []
    if not admin:   # módulos exclusivos do Admin não aparecem para colaboradores
        sql += f" AND NOT (tipo = 'MODULO' AND destino IN ({','.join('?' * len(MODULOS_SO_ADMIN))}))"
        args += sorted(MODULOS_SO_ADMIN)
    if departamento_:
        sql += " AND departamento = ?"
        args.append(departamento_)
    if so_ativos:
        sql += " AND ativo = 1"
    return con.execute(sql + " ORDER BY id", args).fetchall()


def modulo_ativo(con: sqlite3.Connection, codigo: str) -> bool:
    return con.execute("SELECT 1 FROM ganchos WHERE tipo = 'MODULO' AND destino = ? AND ativo = 1",
                       (codigo,)).fetchone() is not None


def modulos_disponiveis(con: sqlite3.Connection, departamento_: str) -> dict:
    usados = {g["destino"] for g in con.execute("SELECT destino FROM ganchos WHERE tipo = 'MODULO'")}
    return {c: m for c, m in MODULOS.items() if m[1] == departamento_ and c not in usados}


def criar_gancho(con: sqlite3.Connection, departamento_: str, tipo: str, nome: str, destino: str, descricao: str,
                 quem: str, agora: dt.datetime) -> int:
    if not departamento(con, departamento_):
        raise ErroGestao("Departamento inválido.")
    descricao = " ".join((descricao or "").split())[:200]
    if tipo == "MODULO":
        if destino not in modulos_disponiveis(con, departamento_):
            raise ErroGestao("Módulo indisponível para este departamento.")
        nome = nome.strip() or MODULOS[destino][0]
    elif tipo == "LINK":
        destino = (destino or "").strip()
        partes = urlsplit(destino)
        if partes.scheme not in ("http", "https") or not partes.netloc or len(destino) > 500:
            raise ErroGestao("Informe um endereço completo começando com http:// ou https://.")
    else:
        raise ErroGestao("Tipo de ferramenta inválido.")
    nome = " ".join((nome or "").split())
    if not 2 <= len(nome) <= 60:
        raise ErroGestao("Informe o nome da ferramenta (2 a 60 caracteres).")
    cur = con.execute("INSERT INTO ganchos (departamento, nome, tipo, destino, descricao, criado_em, criado_por) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (departamento_, nome, tipo, destino, descricao, db.agora_txt(agora), quem))
    return cur.lastrowid


def alternar_gancho(con: sqlite3.Connection, gid: int) -> sqlite3.Row:
    g = con.execute("SELECT * FROM ganchos WHERE id = ?", (gid,)).fetchone()
    if g is None:
        raise ErroGestao("Ferramenta não encontrada.")
    con.execute("UPDATE ganchos SET ativo = 1 - ativo WHERE id = ?", (gid,))
    return g


# ---------------------------------------------------------------------------- notificações (sino)
def notificacoes(con: sqlite3.Connection, usuario: sqlite3.Row, agora: dt.datetime) -> list:
    """Avisos das tarefas das empresas e, para o Admin, eventos críticos de 24 h feitos por OUTRAS pessoas. Cada item tem uma chave estável e o indicador 'lida' (tabela notificacoes_lidas)."""
    itens = []
    admin = usuario["perfil"] == auth.ADMIN
    if admin:
        desde = db.agora_txt(agora - dt.timedelta(hours=24))
        marcas = ",".join("?" * len(auth.EVENTOS_CRITICOS))
        for a in con.execute(f"SELECT * FROM acessos WHERE evento IN ({marcas}) AND data_hora >= ? "
                             "AND (usuario_id IS NULL OR usuario_id <> ?) ORDER BY id DESC LIMIT 10",
                             (*auth.EVENTOS_CRITICOS, desde, usuario["id"])):
            itens.append({"tipo": "evento", "chave": f"evento:{a['id']}",
                          "texto": f"{auth.ROTULOS[a['evento']]}: {a['nome'] or '?'} às {a['data_hora'][11:16]}"
                                   + (f" · {a['detalhe']}" if a["detalhe"] else "")})
        falhas = con.execute("SELECT COUNT(*) n, MAX(id) ultimo FROM acessos WHERE evento = ? AND data_hora >= ?",
                             (auth.LOGIN_FALHA, desde)).fetchone()
        if falhas["n"]:
            itens.append({"tipo": "evento", "chave": f"falhas:{falhas['ultimo']}",
                          "texto": f"{falhas['n']} tentativa(s) de login com senha incorreta em 24 h"})
    from . import tarefas  # import tardio (tarefas depende de carteira)
    from . import pendencias_fiscal, retificacoes
    itens = (retificacoes.notificacoes(con, usuario, agora) + pendencias_fiscal.notificacoes(con, usuario, agora)
             + tarefas.notificacoes(con, usuario, agora) + itens)
    lidas = {r["chave"] for r in con.execute("SELECT chave FROM notificacoes_lidas WHERE usuario_id = ?",
                                             (usuario["id"],))}
    for item in itens:
        item["lida"] = item["chave"] in lidas
    return itens


def marcar_lidas(con: sqlite3.Connection, usuario: sqlite3.Row, agora: dt.datetime) -> int:
    """Marca como lidas as notificações exibidas agora para o usuário (ao abrir o sino)."""
    novas = [n["chave"] for n in notificacoes(con, usuario, agora) if not n["lida"]]
    con.executemany("INSERT OR IGNORE INTO notificacoes_lidas (usuario_id, chave, lida_em) VALUES (?, ?, ?)",
                    [(usuario["id"], c, db.agora_txt(agora)) for c in novas])
    return len(novas)
