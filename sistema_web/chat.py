"""Chat interno (26/11/2026).

Decisões do usuário (26/11/2026): conversa direta entre quaisquer colaboradores (todos os setores); grupos só o
Admin cria (os CANAIS "Avisos gerais" e por setor foram RETIRADOS em 04/12/2026, a pedido do usuário: estavam vazios e
foram apagados; para avisos, grupo com "Só o Admin escreve"); foto do grupo (04/12/2026): só o Admin envia/troca,
PNG/JPG/WEBP até 2 MB, em dados_sistema/chat/grupos/<id>.<ext>, sem coluna no banco; responder/citar e
reagir; editar e apagar a própria mensagem a qualquer tempo, com o original guardado para o Admin (chat_versoes,
somente-inclusão); confirmação de leitura (entregue/lido) só na conversa direta; arquivos de qualquer tipo até
25 MB, guardados para sempre (dados_sistema/chat); presença só Online/Offline (a do sistema); som e notificação;
Admin lê QUALQUER conversa só para leitura (não participa, não marca como lida), cada abertura vai para o log;
aviso fixo de que as conversas são corporativas e podem ser acessadas pela administração.

Tempo real por polling curto (o waitress não tem WebSocket e conexão longa prenderia as 8 threads): conversa aberta
pergunta a cada ~2,5 s "mensagens depois da nº X"; com o chat fechado o contador atualiza a cada ~15 s.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from despesas_auto import util

from . import auth, db

LIMITE_ARQUIVO = 25 * 1024 * 1024
REACOES = ("👍", "❤️", "😂", "😮", "✅", "🙏")
FOTO_LIMITE = 2 * 1024 * 1024
FOTO_TIPOS = (".png", ".jpg", ".jpeg", ".webp")
AVISO = "As conversas deste chat são corporativas e podem ser acessadas pela administração."


class ErroChat(Exception):
    pass


def _admin(u) -> bool:
    return u["perfil"] == auth.ADMIN


# ------------------------------------------------------------------------------------------------ conversas
def remover_canais(con: sqlite3.Connection) -> int:
    """Canais retirados (04/12/2026, pedido do usuário): apaga os canais SEM mensagens (os 4 estavam vazios).
    Canal que tiver mensagem (não deveria existir) fica no banco, mas não aparece em lugar nenhum."""
    ids = [r["id"] for r in con.execute("SELECT c.id FROM chat_conversas c WHERE c.tipo = 'CANAL' AND NOT EXISTS "
                                        "(SELECT 1 FROM chat_mensagens x WHERE x.conversa_id = c.id)")]
    for cid in ids:
        con.execute("DELETE FROM chat_membros WHERE conversa_id = ?", (cid,))
        con.execute("DELETE FROM chat_conversas WHERE id = ?", (cid,))
    return len(ids)


def conversa(con: sqlite3.Connection, cid: int):
    return con.execute("SELECT * FROM chat_conversas WHERE id = ?", (cid,)).fetchone()


def eh_membro(con: sqlite3.Connection, u, conv) -> bool:
    if conv is None or conv["tipo"] == "CANAL":
        return False
    return con.execute("SELECT 1 FROM chat_membros WHERE conversa_id = ? AND usuario_id = ?",
                       (conv["id"], u["id"])).fetchone() is not None


def acesso(con: sqlite3.Connection, u, conv) -> str:
    """'MEMBRO' (lê e escreve), 'SUPERVISAO' (Admin, só leitura) ou '' (sem acesso)."""
    if eh_membro(con, u, conv):
        return "MEMBRO"
    return "SUPERVISAO" if conv is not None and conv["tipo"] != "CANAL" and _admin(u) else ""


def pode_escrever(con, u, conv) -> bool:
    return eh_membro(con, u, conv) and (not conv["so_admin_escreve"] or _admin(u))


def direta(con: sqlite3.Connection, u, outro_id: int, agora: Optional[dt.datetime] = None) -> int:
    outro = con.execute("SELECT * FROM usuarios WHERE id = ? AND ativo = 1", (outro_id,)).fetchone()
    if outro is None or outro["id"] == u["id"]:
        raise ErroChat("Escolha outro colaborador ativo.")
    a, b = sorted((u["id"], outro["id"]))
    chave = f"{a}-{b}"
    r = con.execute("SELECT id FROM chat_conversas WHERE chave = ?", (chave,)).fetchone()
    if r:
        return r["id"]
    agora_txt = db.agora_txt(agora)
    cid = con.execute("INSERT INTO chat_conversas (tipo, chave, criado_em, criado_por) VALUES ('DIRETA', ?, ?, ?)",
                      (chave, agora_txt, u["id"])).lastrowid
    for uid in (a, b):
        con.execute("INSERT INTO chat_membros (conversa_id, usuario_id, entrou_em) VALUES (?, ?, ?)", (cid, uid, agora_txt))
    return cid


def salvar_grupo(con: sqlite3.Connection, admin, gid: Optional[int], nome: str, membros: Iterable[int],
                 so_admin_escreve: bool, agora: Optional[dt.datetime] = None) -> int:
    """Grupo com membros escolhidos (só o Admin cria/edita; o Admin entra sempre)."""
    if not _admin(admin):
        raise ErroChat("Só o Admin cria grupos.")
    nome = re.sub(r"\s+", " ", nome or "").strip()[:60]
    if len(nome) < 3:
        raise ErroChat("Informe o nome do grupo.")
    ids = {int(m) for m in membros if str(m).isdigit()} | {admin["id"]}
    validos = {r["id"] for r in con.execute(f"SELECT id FROM usuarios WHERE ativo = 1 AND id IN "
                                            f"({','.join('?' * len(ids))})", list(ids))}
    if len(validos) < 2:
        raise ErroChat("Escolha ao menos um participante.")
    agora_txt = db.agora_txt(agora)
    if gid:
        g = conversa(con, gid)
        if g is None or g["tipo"] != "GRUPO":
            raise ErroChat("Grupo não encontrado.")
        con.execute("UPDATE chat_conversas SET nome = ?, so_admin_escreve = ? WHERE id = ?",
                    (nome, int(so_admin_escreve), gid))
        con.execute(f"DELETE FROM chat_membros WHERE conversa_id = ? AND usuario_id NOT IN "
                    f"({','.join('?' * len(validos))})", (gid, *validos))
    else:
        gid = con.execute("INSERT INTO chat_conversas (tipo, nome, so_admin_escreve, criado_em, criado_por) "
                          "VALUES ('GRUPO', ?, ?, ?, ?)", (nome, int(so_admin_escreve), agora_txt, admin["id"])).lastrowid
    ultima = conversa(con, gid)["ultima_msg_id"]
    for uid in validos:
        con.execute("INSERT OR IGNORE INTO chat_membros (conversa_id, usuario_id, lida_id, entregue_id, entrou_em) "
                    "VALUES (?, ?, ?, ?, ?)", (gid, uid, ultima, ultima, agora_txt))
    return gid


def membros(con: sqlite3.Connection, conv) -> list:
    return con.execute("SELECT u.id, u.nome, u.departamento, u.perfil FROM chat_membros m JOIN usuarios u "
                       "ON u.id = m.usuario_id WHERE m.conversa_id = ? ORDER BY u.nome COLLATE NOCASE",
                       (conv["id"],)).fetchall()


# ------------------------------------------------------------------------------------------------ foto do grupo
def _assinatura_imagem(conteudo: bytes) -> Optional[str]:
    if conteudo[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if conteudo[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if conteudo[:4] == b"RIFF" and conteudo[8:12] == b"WEBP":
        return ".webp"
    return None


def foto_grupo(pasta: Path, gid: int) -> Optional[Path]:
    """Arquivo da foto do grupo (dados_sistema/chat/grupos/<id>.<ext>) ou None."""
    for ext in (".png", ".jpg", ".webp"):
        p = Path(pasta) / "grupos" / f"{int(gid)}{ext}"
        if p.is_file():
            return p
    return None


def salvar_foto_grupo(con: sqlite3.Connection, admin, gid: int, nome: str, conteudo: Optional[bytes],
                      pasta: Path) -> Optional[Path]:
    """Só o Admin (decisão do usuário, 04/12/2026). conteudo None = remover (volta ao ícone padrão).
    PNG/JPG/WEBP até 2 MB, conferido pela assinatura do arquivo (não só pela extensão)."""
    if not _admin(admin):
        raise ErroChat("Só o Admin troca a foto do grupo.")
    g = conversa(con, gid)
    if g is None or g["tipo"] != "GRUPO":
        raise ErroChat("Grupo não encontrado.")
    ext = None
    if conteudo is not None:
        if not conteudo:
            raise ErroChat("Escolha uma imagem.")
        if len(conteudo) > FOTO_LIMITE:
            raise ErroChat("A foto passa de 2 MB.")
        if Path(nome or "").suffix.lower() not in FOTO_TIPOS:
            raise ErroChat("Use uma imagem PNG, JPG ou WEBP.")
        ext = _assinatura_imagem(conteudo)
        if ext is None:
            raise ErroChat("O arquivo não é uma imagem PNG, JPG ou WEBP válida.")
    destino = Path(pasta) / "grupos"
    destino.mkdir(parents=True, exist_ok=True)
    for velho in (".png", ".jpg", ".webp"):
        (destino / f"{int(gid)}{velho}").unlink(missing_ok=True)
    if ext is None:
        return None
    alvo = destino / f"{int(gid)}{ext}"
    alvo.write_bytes(conteudo)
    return alvo


def _dep(u) -> str:
    return "Admin" if u["perfil"] == auth.ADMIN else {"CONTABIL": "Contábil", "FISCAL": "Fiscal", "DP": "DP"}.get(
        u["departamento"] or "", u["departamento"] or "")


def lista(con: sqlite3.Connection, u, online: Iterable[int], supervisao: bool = False) -> List[Dict]:
    """Conversas do usuário (ou, em supervisão do Admin, todas), com prévia da última mensagem e não lidas."""
    on = set(online)
    if supervisao and _admin(u):
        convs = con.execute("SELECT * FROM chat_conversas WHERE tipo <> 'CANAL' "
                            "ORDER BY ultima_msg_id DESC, id DESC").fetchall()
    else:
        convs = con.execute("SELECT c.* FROM chat_conversas c JOIN chat_membros m ON m.conversa_id = c.id "
                            "WHERE m.usuario_id = ? AND c.tipo <> 'CANAL' ORDER BY c.ultima_msg_id DESC, c.id DESC",
                            (u["id"],)).fetchall()
    out = []
    for c in convs:
        m = con.execute("SELECT lida_id FROM chat_membros WHERE conversa_id = ? AND usuario_id = ?",
                        (c["id"], u["id"])).fetchone()
        nao_lidas = con.execute("SELECT COUNT(*) n FROM chat_mensagens WHERE conversa_id = ? AND id > ? AND "
                                "autor_id <> ?", (c["id"], m["lida_id"], u["id"])).fetchone()["n"] if m else 0
        ult = con.execute("SELECT x.*, u.nome autor FROM chat_mensagens x JOIN usuarios u ON u.id = x.autor_id "
                          "WHERE x.id = ?", (c["ultima_msg_id"],)).fetchone() if c["ultima_msg_id"] else None
        item = {"id": c["id"], "tipo": c["tipo"], "nome": c["nome"] or "", "nao_lidas": nao_lidas,
                "supervisao": m is None, "so_admin_escreve": bool(c["so_admin_escreve"]),
                "ultima": None, "ordem": c["ultima_msg_id"]}
        if c["tipo"] == "DIRETA":
            ps = con.execute("SELECT u.id, u.nome, u.departamento, u.perfil FROM chat_membros m JOIN usuarios u "
                             "ON u.id = m.usuario_id WHERE m.conversa_id = ?", (c["id"],)).fetchall()
            outros = [p for p in ps if p["id"] != u["id"]]
            if m is None:        # supervisão: mostra os dois nomes
                item["nome"] = " × ".join(p["nome"] for p in ps)
            elif outros:
                item.update(nome=outros[0]["nome"], outro_id=outros[0]["id"], setor=_dep(outros[0]),
                            online=outros[0]["id"] in on)
        if ult:
            trecho = "mensagem apagada" if ult["apagado_em"] else (ult["texto"] or "📎 arquivo")
            item["ultima"] = {"autor": ult["autor"], "trecho": trecho[:80], "em": ult["criado_em"]}
        out.append(item)
    return out


# ------------------------------------------------------------------------------------------------ mensagens
def _resumo_resposta(con, mid: Optional[int]) -> Optional[Dict]:
    if not mid:
        return None
    r = con.execute("SELECT x.id, x.texto, x.apagado_em, u.nome autor FROM chat_mensagens x JOIN usuarios u "
                    "ON u.id = x.autor_id WHERE x.id = ?", (mid,)).fetchone()
    if r is None:
        return None
    return {"id": r["id"], "autor": r["autor"], "trecho": "mensagem apagada" if r["apagado_em"] else
            ((r["texto"] or "📎 arquivo")[:120])}


def mensagens(con: sqlite3.Connection, u, conv, depois: int = 0, antes: Optional[int] = None,
              limite: int = 60) -> List[Dict]:
    """Mensagens (ordem crescente). O Admin recebe o texto original das editadas/apagadas."""
    admin = _admin(u)
    if antes:
        rows = con.execute("SELECT * FROM (SELECT x.*, u.nome autor, u.departamento dep, u.perfil perfil FROM "
                           "chat_mensagens x JOIN usuarios u ON u.id = x.autor_id WHERE x.conversa_id = ? AND x.id < ? "
                           "ORDER BY x.id DESC LIMIT ?) ORDER BY id", (conv["id"], antes, limite)).fetchall()
    elif depois:
        rows = con.execute("SELECT x.*, u.nome autor, u.departamento dep, u.perfil perfil FROM chat_mensagens x JOIN "
                           "usuarios u ON u.id = x.autor_id WHERE x.conversa_id = ? AND x.id > ? ORDER BY x.id LIMIT 200",
                           (conv["id"], depois)).fetchall()
    else:
        rows = con.execute("SELECT * FROM (SELECT x.*, u.nome autor, u.departamento dep, u.perfil perfil FROM "
                           "chat_mensagens x JOIN usuarios u ON u.id = x.autor_id WHERE x.conversa_id = ? "
                           "ORDER BY x.id DESC LIMIT ?) ORDER BY id", (conv["id"], limite)).fetchall()
    out = []
    for r in rows:
        apagada = bool(r["apagado_em"])
        m = {"id": r["id"], "autor_id": r["autor_id"], "autor": r["autor"],
             "setor": _dep({"perfil": r["perfil"], "departamento": r["dep"]}), "em": r["criado_em"],
             "texto": "" if apagada else r["texto"], "editada": bool(r["editado_em"]), "apagada": apagada,
             "minha": r["autor_id"] == u["id"], "resposta": _resumo_resposta(con, r["responde_a"]),
             "anexos": [] if apagada else [dict(a) for a in con.execute(
                 "SELECT id, nome, tamanho, tipo FROM chat_anexos WHERE mensagem_id = ? ORDER BY id", (r["id"],))],
             "reacoes": {}}
        for rx in con.execute("SELECT x.emoji, u.nome, x.usuario_id FROM chat_reacoes x JOIN usuarios u ON u.id = "
                              "x.usuario_id WHERE x.mensagem_id = ? ORDER BY x.em", (r["id"],)):
            m["reacoes"].setdefault(rx["emoji"], []).append({"nome": rx["nome"], "eu": rx["usuario_id"] == u["id"]})
        if admin and (r["editado_em"] or apagada):
            m["original"] = [{"acao": v["acao"], "texto": v["texto_antes"], "em": v["em"]} for v in con.execute(
                "SELECT * FROM chat_versoes WHERE mensagem_id = ? ORDER BY id", (r["id"],))]
            if apagada:   # o Admin vê o que estava escrito e os anexos que existiam
                m["anexos"] = [dict(a) for a in con.execute(
                    "SELECT id, nome, tamanho, tipo FROM chat_anexos WHERE mensagem_id = ? ORDER BY id", (r["id"],))]
        out.append(m)
    return out


def leitura_direta(con: sqlite3.Connection, u, conv) -> Optional[Dict]:
    """Conversa direta: até onde o outro participante recebeu e leu (✓ entregue / ✓✓ lida).

    Regra assimétrica (pedido do usuário, 26/11/2026): Colaborador conversando com Admin NUNCA recebe a entrega nem a
    leitura do Admin — a resposta da API já vem zerada (fica só "Enviada"); o registro real continua no banco e o
    contador do próprio Admin funciona normalmente. Admin vendo o Colaborador, Colaborador ↔ Colaborador e
    Admin ↔ Admin: leitura mútua normal. Supervisão do Admin não é membro, logo nunca marca nada como lido."""
    if conv["tipo"] != "DIRETA":
        return None
    r = con.execute("SELECT m.entregue_id, m.lida_id, u.perfil FROM chat_membros m JOIN usuarios u ON u.id = m.usuario_id "
                    "WHERE m.conversa_id = ? AND m.usuario_id <> ?", (conv["id"], u["id"])).fetchone()
    if r is None:
        return None
    if not _admin(u) and r["perfil"] == auth.ADMIN:
        return {"entregue": 0, "lida": 0}
    return {"entregue": r["entregue_id"], "lida": r["lida_id"]}


def enviar(con: sqlite3.Connection, u, conv, texto: str, responde_a: Optional[int], arquivos, pasta: Path,
           agora: Optional[dt.datetime] = None) -> int:
    if not pode_escrever(con, u, conv):
        raise ErroChat("Você não pode escrever nesta conversa." if eh_membro(con, u, conv) else
                       "Você não participa desta conversa.")
    texto = (texto or "").replace("\r\n", "\n").strip()[:8000]
    arquivos = [(n, c) for n, c in (arquivos or []) if n and c]
    if not texto and not arquivos:
        raise ErroChat("Mensagem vazia.")
    for n, c in arquivos:
        if len(c) > LIMITE_ARQUIVO:
            raise ErroChat(f"\"{n}\" passa de 25 MB.")
    if responde_a:
        r = con.execute("SELECT conversa_id FROM chat_mensagens WHERE id = ?", (responde_a,)).fetchone()
        if r is None or r["conversa_id"] != conv["id"]:
            responde_a = None
    agora_txt = db.agora_txt(agora)
    con.execute("BEGIN IMMEDIATE")
    try:
        mid = con.execute("INSERT INTO chat_mensagens (conversa_id, autor_id, texto, responde_a, criado_em) "
                          "VALUES (?, ?, ?, ?, ?)", (conv["id"], u["id"], texto, responde_a, agora_txt)).lastrowid
        destino = Path(pasta) / str(conv["id"])
        destino.mkdir(parents=True, exist_ok=True)
        for i, (nome, conteudo) in enumerate(arquivos):
            seguro = re.sub(r"[^\w.\- ()]", "_", Path(nome).name)[:120] or "arquivo"
            rel = f"{conv['id']}/{mid}_{i}_{seguro}"
            (Path(pasta) / rel).write_bytes(conteudo)
            con.execute("INSERT INTO chat_anexos (mensagem_id, nome, caminho, tamanho, tipo, sha) VALUES (?, ?, ?, ?, ?, ?)",
                        (mid, seguro, rel, len(conteudo), _tipo(seguro), hashlib.sha256(conteudo).hexdigest()))
        con.execute("UPDATE chat_conversas SET ultima_msg_id = ? WHERE id = ?", (mid, conv["id"]))
        con.execute("UPDATE chat_membros SET lida_id = ?, entregue_id = ? WHERE conversa_id = ? AND usuario_id = ?",
                    (mid, mid, conv["id"], u["id"]))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return mid


def _tipo(nome: str) -> str:
    ext = Path(nome).suffix.lower()
    if ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
        return "imagem"
    return {".pdf": "pdf", ".xlsx": "planilha", ".xls": "planilha", ".xlsm": "planilha", ".csv": "planilha",
            ".xml": "xml", ".docx": "documento", ".doc": "documento", ".txt": "texto", ".zip": "zip"}.get(ext, "arquivo")


def _minha(con, u, mid: int):
    r = con.execute("SELECT * FROM chat_mensagens WHERE id = ?", (mid,)).fetchone()
    if r is None or r["autor_id"] != u["id"]:
        raise ErroChat("Só o autor pode alterar a mensagem.")
    if r["apagado_em"]:
        raise ErroChat("Mensagem já apagada.")
    return r


def editar(con: sqlite3.Connection, u, mid: int, texto: str, agora: Optional[dt.datetime] = None) -> None:
    r = _minha(con, u, mid)
    texto = (texto or "").replace("\r\n", "\n").strip()[:8000]
    if not texto:
        raise ErroChat("Texto vazio: para tirar a mensagem, use Apagar.")
    if texto == r["texto"]:
        return
    agora_txt = db.agora_txt(agora)
    con.execute("INSERT INTO chat_versoes (mensagem_id, acao, texto_antes, em) VALUES (?, 'EDITOU', ?, ?)",
                (mid, r["texto"], agora_txt))
    con.execute("UPDATE chat_mensagens SET texto = ?, editado_em = ? WHERE id = ?", (texto, agora_txt, mid))


def apagar(con: sqlite3.Connection, u, mid: int, agora: Optional[dt.datetime] = None) -> None:
    r = _minha(con, u, mid)
    agora_txt = db.agora_txt(agora)
    con.execute("INSERT INTO chat_versoes (mensagem_id, acao, texto_antes, em) VALUES (?, 'APAGOU', ?, ?)",
                (mid, r["texto"], agora_txt))
    con.execute("UPDATE chat_mensagens SET apagado_em = ? WHERE id = ?", (agora_txt, mid))
    con.execute("DELETE FROM chat_reacoes WHERE mensagem_id = ?", (mid,))


def reagir(con: sqlite3.Connection, u, mid: int, emoji: str, agora: Optional[dt.datetime] = None) -> None:
    if emoji not in REACOES:
        raise ErroChat("Reação inválida.")
    r = con.execute("SELECT * FROM chat_mensagens WHERE id = ?", (mid,)).fetchone()
    if r is None or r["apagado_em"] or not eh_membro(con, u, conversa(con, r["conversa_id"])):
        raise ErroChat("Mensagem indisponível.")
    if con.execute("DELETE FROM chat_reacoes WHERE mensagem_id = ? AND usuario_id = ? AND emoji = ?",
                   (mid, u["id"], emoji)).rowcount == 0:
        con.execute("INSERT INTO chat_reacoes (mensagem_id, usuario_id, emoji, em) VALUES (?, ?, ?, ?)",
                    (mid, u["id"], emoji, db.agora_txt(agora)))


def marcar_lida(con: sqlite3.Connection, u, conv, ate_id: int) -> None:
    """Só para membros (supervisão do Admin nunca marca como lida)."""
    con.execute("UPDATE chat_membros SET lida_id = MAX(lida_id, ?), entregue_id = MAX(entregue_id, ?) "
                "WHERE conversa_id = ? AND usuario_id = ?", (ate_id, ate_id, conv["id"], u["id"]))


def novidades(con: sqlite3.Connection, u, desde: int = 0) -> Dict:
    """Contador de não lidas + mensagens novas de outros (para som/notificação). Marca como 'entregue'."""
    rows = con.execute("SELECT m.conversa_id, m.lida_id, c.tipo, c.nome, c.ultima_msg_id FROM chat_membros m "
                       "JOIN chat_conversas c ON c.id = m.conversa_id WHERE m.usuario_id = ? AND c.tipo <> 'CANAL'",
                       (u["id"],)).fetchall()
    por, total = {}, 0
    for r in rows:
        if r["ultima_msg_id"] > r["lida_id"]:
            n = con.execute("SELECT COUNT(*) n FROM chat_mensagens WHERE conversa_id = ? AND id > ? AND autor_id <> ?",
                            (r["conversa_id"], r["lida_id"], u["id"])).fetchone()["n"]
            if n:
                por[str(r["conversa_id"])] = n
                total += n
    con.execute("UPDATE chat_membros SET entregue_id = (SELECT ultima_msg_id FROM chat_conversas c WHERE c.id = "
                "chat_membros.conversa_id) WHERE usuario_id = ? AND entregue_id < (SELECT ultima_msg_id FROM "
                "chat_conversas c WHERE c.id = chat_membros.conversa_id)", (u["id"],))
    cursor = con.execute("SELECT COALESCE(MAX(id), 0) m FROM chat_mensagens").fetchone()["m"]
    novas = []
    if desde:
        for x in con.execute("SELECT x.id, x.conversa_id, x.texto, u2.nome autor, c.tipo, c.nome FROM chat_mensagens x "
                             "JOIN chat_membros m ON m.conversa_id = x.conversa_id AND m.usuario_id = ? "
                             "JOIN usuarios u2 ON u2.id = x.autor_id JOIN chat_conversas c ON c.id = x.conversa_id "
                             "WHERE x.id > ? AND x.autor_id <> ? AND x.apagado_em IS NULL AND x.id > m.lida_id AND c.tipo <> 'CANAL' "
                             "ORDER BY x.id DESC LIMIT 5", (u["id"], desde, u["id"])):
            novas.append({"id": x["id"], "conversa": x["conversa_id"], "autor": x["autor"],
                          "onde": x["nome"] if x["tipo"] != "DIRETA" else "", "trecho": (x["texto"] or "📎 arquivo")[:120]})
    return {"total": total, "por_conversa": por, "cursor": cursor, "novas": novas}


def busca(con: sqlite3.Connection, u, q: str) -> Dict:
    """Pessoas (nome/setor), mensagens e arquivos nas conversas do usuário (Admin: em todas)."""
    q = (q or "").strip()
    if len(q) < 2:
        return {"pessoas": [], "mensagens": [], "arquivos": []}
    t = util.norm_txt(q)
    pessoas = [{"id": p["id"], "nome": p["nome"], "setor": _dep(p)} for p in con.execute(
        "SELECT id, nome, departamento, perfil FROM usuarios WHERE ativo = 1 AND excluido_em IS NULL AND id <> ? "
        "ORDER BY nome COLLATE NOCASE", (u["id"],)) if t in util.norm_txt(p["nome"] + " " + _dep(p))][:10]
    if _admin(u):
        ids = [r["id"] for r in con.execute("SELECT id FROM chat_conversas WHERE tipo <> 'CANAL'")]
    else:
        ids = [r["conversa_id"] for r in con.execute("SELECT m.conversa_id FROM chat_membros m JOIN chat_conversas c "
                                                     "ON c.id = m.conversa_id WHERE m.usuario_id = ? AND "
                                                     "c.tipo <> 'CANAL'", (u["id"],))]
    if not ids:
        return {"pessoas": pessoas, "mensagens": [], "arquivos": []}
    marc = ",".join("?" * len(ids))
    like = f"%{q}%"
    msgs = [{"id": r["id"], "conversa": r["conversa_id"], "autor": r["autor"], "trecho": r["texto"][:140], "em": r["criado_em"]}
            for r in con.execute(f"SELECT x.id, x.conversa_id, x.texto, x.criado_em, u.nome autor FROM chat_mensagens x "
                                 f"JOIN usuarios u ON u.id = x.autor_id WHERE x.conversa_id IN ({marc}) AND x.apagado_em IS NULL "
                                 f"AND x.texto LIKE ? ORDER BY x.id DESC LIMIT 30", (*ids, like))]
    arqs = [{"id": r["id"], "nome": r["nome"], "conversa": r["conversa_id"], "em": r["criado_em"]}
            for r in con.execute(f"SELECT a.id, a.nome, x.conversa_id, x.criado_em FROM chat_anexos a JOIN chat_mensagens x "
                                 f"ON x.id = a.mensagem_id WHERE x.conversa_id IN ({marc}) AND x.apagado_em IS NULL "
                                 f"AND a.nome LIKE ? ORDER BY a.id DESC LIMIT 20", (*ids, like))]
    return {"pessoas": pessoas, "mensagens": msgs, "arquivos": arqs}


def anexo(con: sqlite3.Connection, u, aid: int):
    """(linha do anexo, caminho relativo) se o usuário pode baixar (membro; Admin sempre)."""
    a = con.execute("SELECT a.*, x.conversa_id, x.apagado_em FROM chat_anexos a JOIN chat_mensagens x ON x.id = "
                    "a.mensagem_id WHERE a.id = ?", (aid,)).fetchone()
    if a is None:
        return None
    conv = conversa(con, a["conversa_id"])
    if _admin(u) or (eh_membro(con, u, conv) and not a["apagado_em"]):
        return a
    return None
