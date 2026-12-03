"""Backup do sistema para o Z: (o PC servidor não tem backup; o Z: tem).

Cada backup cria  <destino>/<AAAAMMDD_HHMMSS>/  com:
    sistema.db        cópia consistente do banco (API de backup do SQLite, mesmo com o sistema em uso)
    base/<CNPJ>/...   CSVs e config.json da base de conhecimento (sem as pastas _backup internas)
e espelha  <destino>/execucoes/, chat/ e nf/  (arquivos enviados e gerados; só copia o que ainda não está lá - nunca
apaga). Comprovantes das etapas NÃO entram (ficam só 1 mês, decisão do usuário de 30/11/2026).
Teste de restauro (30/11/2026): depois de cada backup, a cópia do banco é aberta numa pasta temporária e conferida
(integridade do SQLite, versão do esquema e contagem das tabelas principais); o resultado fica na tela.
Mantém os 30 backups mais recentes do banco/base. Roda ao iniciar o servidor e a cada 24 h enquanto ele estiver
ligado (verificação de hora em hora); também pode ser disparado pela tela.
"""
from __future__ import annotations

import datetime as dt
import logging
import shutil
import sqlite3
import threading
from pathlib import Path
from typing import Callable, Optional, Tuple

from . import db

MANTER = 30
INTERVALO = dt.timedelta(hours=24)
log = logging.getLogger("sistema_web")


class Backup:
    def __init__(self, caminho_db: Path, pasta_dados: Path, pasta_base: Path, destino: Optional[Path],
                 relogio: Callable[[], dt.datetime] = dt.datetime.now):
        self.caminho_db = caminho_db
        self.pasta_dados = pasta_dados
        self.pasta_base = pasta_base
        self.destino = Path(destino) if destino else None
        self.agora = relogio
        self._trava = threading.Lock()
        self._parar = threading.Event()

    # ------------------------------------------------------------------ estado
    def situacao(self, con: sqlite3.Connection) -> dict:
        return {"destino": str(self.destino) if self.destino else "",
                "ultimo_ok": db.ler_parametro(con, "backup_ultimo_ok"),
                "ultimo_erro": db.ler_parametro(con, "backup_ultimo_erro"),
                "erro_em": db.ler_parametro(con, "backup_erro_em"),
                "restauro_em": db.ler_parametro(con, "restauro_teste_em"),
                "restauro_ok": db.ler_parametro(con, "restauro_teste_ok") == "1",
                "restauro_msg": db.ler_parametro(con, "restauro_teste_msg")}

    def _registrar(self, ok: bool, detalhe: str, nome: str) -> None:
        con = db.conectar(self.caminho_db)
        try:
            agora = db.agora_txt(self.agora())
            if ok:
                db.gravar_parametro(con, "backup_ultimo_ok", agora)
                db.gravar_parametro(con, "backup_ultimo_erro", "")
            else:
                db.gravar_parametro(con, "backup_ultimo_erro", detalhe)
                db.gravar_parametro(con, "backup_erro_em", agora)
            con.execute("INSERT INTO eventos (data_hora, nome, ip, acao, execucao_id, detalhe) VALUES (?, ?, NULL, ?, "
                        "NULL, ?)", (agora, nome, "BACKUP_OK" if ok else "BACKUP_ERRO", detalhe[:500]))
        finally:
            con.close()

    # ------------------------------------------------------------------ execução
    def executar(self, nome: str = "(automático)") -> Tuple[bool, str]:
        if not self.destino:
            return False, "Pasta de backup não configurada."
        if not self._trava.acquire(blocking=False):
            return False, "Já há um backup em andamento."
        try:
            pasta = self.destino / self.agora().strftime("%Y%m%d_%H%M%S")
            try:
                pasta.mkdir(parents=True, exist_ok=False)
                self._copiar_banco(pasta / "sistema.db")
                n_base = self._copiar_base(pasta / "base")
                n_exec = self._espelhar(self.pasta_dados / "execucoes", self.destino / "execucoes")
                n_exec += self._espelhar(self.pasta_dados / "chat", self.destino / "chat")
                n_exec += self._espelhar(self.pasta_dados / "nf", self.destino / "nf")
                self._limpar_antigos()
            except OSError as exc:
                msg = f"Falha no backup para {self.destino}: {exc.strerror or exc}"
                log.error(msg)
                self._registrar(False, msg, nome)
                return False, msg + " (o Z: está acessível?)"
            msg = f"Backup em {pasta.name}: banco + {n_base} arquivo(s) da base + {n_exec} arquivo(s) novo(s) de execuções/chat/NF."
            self._registrar(True, msg, nome)
            ok_r, msg_r = self.testar_restauro(pasta / "sistema.db")
            return True, f"{msg} {msg_r}"
        finally:
            self._trava.release()

    # ------------------------------------------------------------------ teste de restauro
    TABELAS_CONFERIDAS = ("usuarios", "empresas", "tarefas", "tarefa_etapas", "acessos")

    def testar_restauro(self, copia: Optional[Path] = None) -> Tuple[bool, str]:
        """Abre a cópia do banco (a mais recente, se não informada) numa pasta temporária e confere."""
        import tempfile
        if copia is None:
            copia = self.ultimo_backup()
        if copia is None or not copia.exists():
            return self._resultado_restauro(False, "Nenhuma cópia do banco encontrada no destino do backup.")
        try:
            with tempfile.TemporaryDirectory(prefix="restauro_") as tmp:
                alvo = Path(tmp) / "sistema.db"
                shutil.copy2(copia, alvo)
                c = sqlite3.connect(str(alvo))
                try:
                    integ = c.execute("PRAGMA integrity_check").fetchone()[0]
                    versao = c.execute("PRAGMA user_version").fetchone()[0]
                    contagem = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in self.TABELAS_CONFERIDAS}
                finally:
                    c.close()
        except (OSError, sqlite3.Error) as exc:
            return self._resultado_restauro(False, f"Restauro de {copia.parent.name} falhou: {exc}")
        atual = sqlite3.connect(str(self.caminho_db))
        try:
            versao_atual = atual.execute("PRAGMA user_version").fetchone()[0]
        finally:
            atual.close()
        if integ != "ok":
            return self._resultado_restauro(False, f"Cópia {copia.parent.name} com defeito: {integ}")
        if versao != versao_atual:
            return self._resultado_restauro(False, f"Cópia {copia.parent.name} na versão {versao} do banco; o sistema "
                                                   f"está na {versao_atual}.")
        if not contagem["usuarios"]:
            return self._resultado_restauro(False, f"Cópia {copia.parent.name} sem usuários.")
        resumo = ", ".join(f"{t} {n}" for t, n in contagem.items())
        return self._resultado_restauro(True, f"Restauro testado em {copia.parent.name}: íntegro ({resumo}).")

    def ultimo_backup(self) -> Optional[Path]:
        if not self.destino or not self.destino.is_dir():
            return None
        pastas = sorted(d for d in self.destino.iterdir() if d.is_dir() and len(d.name) == 15 and d.name[8] == "_"
                        and (d / "sistema.db").exists())
        return (pastas[-1] / "sistema.db") if pastas else None

    def _resultado_restauro(self, ok: bool, msg: str) -> Tuple[bool, str]:
        con = db.conectar(self.caminho_db)
        try:
            db.gravar_parametro(con, "restauro_teste_em", db.agora_txt(self.agora()))
            db.gravar_parametro(con, "restauro_teste_ok", "1" if ok else "0")
            db.gravar_parametro(con, "restauro_teste_msg", msg[:400])
        finally:
            con.close()
        (log.info if ok else log.error)(msg)
        return ok, msg

    def _copiar_banco(self, destino: Path) -> None:
        origem = sqlite3.connect(str(self.caminho_db))
        copia = sqlite3.connect(str(destino))
        try:
            with copia:
                origem.backup(copia)
        finally:
            copia.close()
            origem.close()

    def _copiar_base(self, destino: Path) -> int:
        n = 0
        if not self.pasta_base.is_dir():
            return 0
        for arq in self.pasta_base.rglob("*"):
            rel = arq.relative_to(self.pasta_base)
            if not arq.is_file() or "_backup" in rel.parts or arq.name.startswith(("~", ".")):
                continue
            alvo = destino / rel
            alvo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(arq, alvo)
            n += 1
        return n

    @staticmethod
    def _espelhar(origem: Path, destino: Path) -> int:
        n = 0
        if not origem.is_dir():
            return 0
        for arq in origem.rglob("*"):
            if not arq.is_file():
                continue
            alvo = destino / arq.relative_to(origem)
            if alvo.exists() and alvo.stat().st_size == arq.stat().st_size:
                continue
            alvo.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(arq, alvo)
            n += 1
        return n

    def _limpar_antigos(self) -> None:
        pastas = sorted(d for d in self.destino.iterdir() if d.is_dir() and len(d.name) == 15 and d.name[8] == "_"
                        and d.name.replace("_", "").isdigit())
        for velha in pastas[:-MANTER]:
            shutil.rmtree(velha, ignore_errors=True)

    # ------------------------------------------------------------------ agendamento
    def precisa(self) -> bool:
        con = db.conectar(self.caminho_db)
        try:
            ultimo = db.ler_parametro(con, "backup_ultimo_ok")
        finally:
            con.close()
        if not ultimo:
            return True
        return self.agora() - dt.datetime.strptime(ultimo, "%Y-%m-%d %H:%M:%S") >= INTERVALO

    def iniciar_agendamento(self, verificar_a_cada_s: int = 3600) -> None:
        if not self.destino:
            return

        def laco():
            while not self._parar.is_set():
                try:
                    if self.precisa():
                        self.executar()
                except Exception:  # noqa: BLE001 - o agendador nunca pode derrubar o servidor
                    log.exception("Falha no agendamento do backup")
                self._parar.wait(verificar_a_cada_s)
        threading.Thread(target=laco, daemon=True, name="backup-agendado").start()

    def parar(self) -> None:
        self._parar.set()
