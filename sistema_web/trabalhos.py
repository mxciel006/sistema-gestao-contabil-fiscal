"""Trabalhos pesados em processo separado (03/12/2026, teste de carga; autorizado pelo usuário).

Por quê: o Python executa uma thread por vez (GIL). Gerar DANFE (fpdf2), Word (python-docx) e Excel (openpyxl) é
código Python puro que leva segundos; enquanto roda no processo do servidor, TODAS as outras telas ficam de 10 a 80
vezes mais lentas (medido: "Tarefas do setor" 65 ms -> 5,3 s durante um DANFE de 40 notas). Num processo filho o
trabalho não disputa o GIL do servidor (medido: a mesma tela ficou em 64-83 ms). Ver docs/TESTE_CARGA_2026-12-03.md.

Uso:  trab.executar(funcao, *args)  -> devolve o resultado (bloqueia só a requisição que pediu).
- `funcao` precisa ser de nível de módulo (vai para o filho por pickle), e argumentos/resultado também.
- processos=0 (testes) ou falha ao criar o pool = roda no próprio processo, como antes.
- Se o processo filho morrer (BrokenProcessPool), o pool é recriado e o trabalho roda no próprio processo nessa vez.
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from typing import Any, Callable, Optional

_log = logging.getLogger(__name__)


def _aquecer() -> bool:
    """Roda no filho: importa as bibliotecas pesadas uma vez (o 1º lote não paga os ~5 s de importação)."""
    import importlib
    for nome in ("sistema_web.danfe_lote", "sistema_web.confronto_nfe", "sistema_web.confronto_nfe_word",
                 "sistema_web.calc_excel", "openpyxl", "docx", "fpdf", "pypdf"):
        try:
            importlib.import_module(nome)
        except ImportError:
            pass
    try:
        import brazilfiscalreport.danfe  # noqa: F401
    except ImportError:
        pass
    return True


class Trabalhos:
    def __init__(self, processos: int = 2):
        self.processos = processos
        self._pool: Optional[ProcessPoolExecutor] = None
        self._trava = threading.Lock()

    def _obter(self) -> Optional[ProcessPoolExecutor]:
        if self.processos <= 0:
            return None
        with self._trava:
            if self._pool is None:
                try:
                    self._pool = ProcessPoolExecutor(max_workers=self.processos)
                except (OSError, ValueError, NotImplementedError) as exc:   # ambiente sem multiprocessing
                    _log.warning("Trabalhos pesados no próprio processo (pool indisponível: %s)", exc)
                    self.processos = 0
                    return None
            return self._pool

    def executar(self, funcao: Callable, *args: Any, **kw: Any) -> Any:
        pool = self._obter()
        if pool is None:
            return funcao(*args, **kw)
        try:
            return pool.submit(funcao, *args, **kw).result()
        except BrokenProcessPool:
            _log.exception("Processo de trabalhos pesados caiu; recriando e rodando este no próprio processo")
            with self._trava:
                if self._pool is pool:
                    self._pool = None
            pool.shutdown(wait=False, cancel_futures=True)
            return funcao(*args, **kw)

    def aquecer(self) -> None:
        """Sobe os processos e importa as bibliotecas em segundo plano (chamado ao iniciar o servidor)."""
        pool = self._obter()
        if pool is None:
            return
        for _ in range(self.processos):
            pool.submit(_aquecer)

    def desligar(self) -> None:
        with self._trava:
            pool, self._pool = self._pool, None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
