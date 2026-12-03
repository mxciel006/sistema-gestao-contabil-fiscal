"""Presença em tempo real (Online/Offline), 25/11/2026.

Cada aba aberta manda um sinal de vida (static/menu.js) a cada INTERVALO; a pessoa fica Online enquanto alguma aba
dela tiver sinal nos últimos LIMITE segundos (tolera uma falha de rede passageira). Ao fechar a aba, o navegador
avisa (sendBeacon) e ela sai na hora; se o aviso não chegar, cai sozinha pelo LIMITE.

Estado em memória (um único processo waitress; ~15 pessoas). Só o "visto por último" vai para o banco
(usuarios.visto_em), no máximo a cada GRAVAR_A_CADA por pessoa e ao sair, para não disputar escrita no SQLite.
Nada disso entra no log de acessos nem renova a sessão (a inatividade continua contando só pelos cliques).
"""
from __future__ import annotations

import datetime as dt
import threading
from typing import Dict, Iterable, Optional, Set

INTERVALO = 60                                  # segundos entre sinais (o que for mais leve; decisão do usuário)
LIMITE = dt.timedelta(seconds=150)              # 2,5 intervalos sem sinal = Offline
GRAVAR_A_CADA = dt.timedelta(minutes=5)         # "visto por último" no banco
FORMATO = "%Y-%m-%d %H:%M:%S"


class Presenca:
    def __init__(self) -> None:
        self._trava = threading.Lock()
        self._abas: Dict[int, Dict[str, tuple]] = {}      # uid -> {aba: (momento do sinal, marca do navegador)}
        self._visto: Dict[int, dt.datetime] = {}           # uid -> último sinal (memória)
        self._gravado: Dict[int, dt.datetime] = {}         # uid -> quando o visto_em foi gravado

    def sinal(self, uid: int, aba: str, marca: float, momento: dt.datetime) -> None:
        with self._trava:
            abas = self._abas.setdefault(uid, {})
            anterior = abas.get(aba)
            if anterior is None or marca >= anterior[1]:
                abas[aba] = (momento, marca)
            self._visto[uid] = momento

    def saiu(self, uid: int, aba: str, marca: float, momento: dt.datetime) -> None:
        """Aba fechada/navegando. Ignora aviso atrasado: se a mesma aba já mandou sinal mais novo (outra página
        carregada na mesma aba), ela continua."""
        with self._trava:
            abas = self._abas.get(uid, {})
            atual = abas.get(aba)
            if atual is not None and atual[1] <= marca:
                del abas[aba]
            self._visto[uid] = momento

    def sair_de_tudo(self, uid: int, momento: dt.datetime) -> None:
        """Logout ou sessão encerrada: todas as abas saem."""
        with self._trava:
            self._abas.pop(uid, None)
            self._visto[uid] = momento

    def online(self, momento: dt.datetime) -> Set[int]:
        with self._trava:
            vivos = set()
            for uid, abas in list(self._abas.items()):
                for aba, (quando, _marca) in list(abas.items()):
                    if momento - quando > LIMITE:
                        del abas[aba]                       # limpa abas mortas (fechamento brusco, rede caiu)
                if abas:
                    vivos.add(uid)
                else:
                    del self._abas[uid]
            return vivos

    def visto(self, uid: int) -> Optional[dt.datetime]:
        with self._trava:
            return self._visto.get(uid)

    def gravar(self, con, uid: int, momento: dt.datetime, forcar: bool = False) -> None:
        """Grava usuarios.visto_em se passou GRAVAR_A_CADA desde a última gravação (ou se forcar)."""
        with self._trava:
            ultimo = self._gravado.get(uid)
            if not forcar and ultimo is not None and momento - ultimo < GRAVAR_A_CADA:
                return
            self._gravado[uid] = momento
        con.execute("UPDATE usuarios SET visto_em = ? WHERE id = ?", (momento.strftime(FORMATO), uid))


def ha_quanto(quando: Optional[dt.datetime], momento: dt.datetime) -> str:
    """'há 12 min' (decisão do usuário, 25/11/2026)."""
    if quando is None:
        return "nunca acessou"
    seg = max(0, int((momento - quando).total_seconds()))
    if seg < 60:
        return "há menos de 1 min"
    if seg < 3600:
        return f"há {seg // 60} min"
    if seg < 86400:
        return f"há {seg // 3600} h"
    dias = seg // 86400
    return f"há {dias} dia{'s' if dias > 1 else ''}"


def ler_data(texto: Optional[str]) -> Optional[dt.datetime]:
    if not texto:
        return None
    try:
        return dt.datetime.strptime(texto[:19], FORMATO)
    except ValueError:
        return None


def equipe(con, presenca: Presenca, momento: dt.datetime, online: Iterable[int], admin: bool) -> list:
    """Usuários ativos com status; 'visto' (texto) só para o Admin. Ordem: setor, online primeiro, nome."""
    on = set(online)
    linhas = con.execute(
        "SELECT u.id, u.nome, u.perfil, u.departamento, d.nome dep_nome, u.visto_em, "
        "(SELECT MAX(data_hora) FROM acessos a WHERE a.usuario_id = u.id AND a.evento = 'LOGIN_OK') ultimo_login "
        "FROM usuarios u LEFT JOIN departamentos d ON d.codigo = u.departamento WHERE u.ativo = 1").fetchall()
    out = []
    for r in linhas:
        grupo = "Admin" if r["perfil"] == "ADMIN" else ("Dep. " + r["dep_nome"] if r["dep_nome"] else "Sem setor")
        item = {"id": r["id"], "nome": r["nome"], "grupo": grupo, "online": r["id"] in on}
        if admin:
            quando = presenca.visto(r["id"]) or ler_data(r["visto_em"]) or ler_data(r["ultimo_login"])
            item["visto"] = "online agora" if item["online"] else ha_quanto(quando, momento)
        out.append(item)
    out.sort(key=lambda i: (i["grupo"] != "Admin", i["grupo"], not i["online"], i["nome"].lower()))
    return out
