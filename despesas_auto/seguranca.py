"""Proteções de integridade: config por empresa, conferência com rodapé, pagamentos, backup e trava da base."""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


# ---------------------------------------------------------------------------------------------
# A1) Dinheiro em Decimal (evita 0.1+0.2 e batimentos "quase" corretos)
# ---------------------------------------------------------------------------------------------
def dec(v) -> Decimal:
    return Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------------------------
# A2) Configuração por empresa (substitui constantes engessadas)
# ---------------------------------------------------------------------------------------------
CONFIG_PADRAO = {
    "grupos_excluidos": [],                 # classificações de conta fora da Despesas (ex.: folha, impostos)
    "prefixo_historico_despesa": "REFERENTE A",
    "tolerancia_valor": "0.02",             # R$ - comparação de pagamento x lançamento (até 0,02 = arredondamento)
    "tolerancia_rodape": "0.01",            # R$ - batimento com o rodapé do ERP
    "bloquear_se_rodape_divergir": True,
}


def carregar_config(pasta_empresa: Path) -> dict:
    """Lê base/<CNPJ>/config.json; cria com o padrão se não existir. Erro claro se o JSON estiver quebrado."""
    p = Path(pasta_empresa) / "config.json"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(CONFIG_PADRAO, ensure_ascii=False, indent=2), encoding="utf-8")
        return dict(CONFIG_PADRAO)
    try:
        cfg = json.loads(p.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"config.json da empresa inválido (linha {exc.lineno}, coluna {exc.colno}): corrija ou apague o arquivo.") from exc
    desconhecidas = set(cfg) - set(CONFIG_PADRAO)
    if desconhecidas:
        raise ValueError(f"config.json: chave(s) desconhecida(s): {', '.join(sorted(desconhecidas))}")
    return {**CONFIG_PADRAO, **cfg}


# ---------------------------------------------------------------------------------------------
# A3) Conferência com o rodapé do ERP - bloqueante, e contando linhas descartadas
# ---------------------------------------------------------------------------------------------
class ErroIntegridade(Exception):
    """Dados de origem não batem com o rodapé do relatório: gerar a Despesas seria arriscado."""


def conferir_lancamentos(arquivo: str, valores_deb: Iterable[Decimal], valores_cred: Iterable[Decimal],
                         rodape: dict, tol: Decimal, bloquear: bool = True,
                         qtd_lidos: Optional[int] = None) -> List[str]:
    """Compara débitos, créditos e QUANTIDADE lida com o rodapé. Retorna avisos; levanta erro se bloquear."""
    deb, cred = list(valores_deb), list(valores_cred)
    problemas = []
    td, tc, qtd = rodape.get("total_debitos"), rodape.get("total_creditos"), rodape.get("qtd_lancamentos")
    if td is not None and abs(sum(deb, Decimal(0)) - dec(td)) > tol:
        problemas.append(f"débitos lidos {sum(deb, Decimal(0))} x rodapé {dec(td)}")
    if tc is not None and abs(sum(cred, Decimal(0)) - dec(tc)) > tol:
        problemas.append(f"créditos lidos {sum(cred, Decimal(0))} x rodapé {dec(tc)}")
    lidos = qtd_lidos if qtd_lidos is not None else max(len(deb), len(cred))
    if qtd is not None and int(qtd) != lidos:
        problemas.append(f"{lidos} lançamentos lidos x {int(qtd)} no rodapé (linha(s) descartada(s) na leitura)")
    if problemas and bloquear:
        raise ErroIntegridade(f"{arquivo}: leitura não bate com o rodapé do ERP - " + "; ".join(problemas)
                              + ". Confira se o relatório foi exportado completo/sem filtro.")
    return [f"{arquivo}: {p}" for p in problemas]


# ---------------------------------------------------------------------------------------------
# A4) Pagamentos: índice por conta, 1 pagamento só baixa o que ele cobre
# ---------------------------------------------------------------------------------------------
@dataclass
class Pgto:
    debito: int
    credito: int
    valor: Decimal
    data: "datetime.date"
    usado: Decimal = Decimal(0)           # quanto do pagamento já foi consumido
    historico: str = ""                   # histórico do lançamento de pagamento (traz o nº do documento)

    @property
    def documentos(self) -> set:
        """Números (3+ dígitos, sem zeros à esquerda) citados no histórico: '... 5568/E' -> {'5568'}."""
        return {n.lstrip("0") for n in re.findall(r"\d+", self.historico) if len(n.lstrip("0")) >= 3}

    @property
    def saldo(self) -> Decimal:
        return self.valor - self.usado


def indexar_pagamentos(pagamentos: Iterable[Pgto]) -> Dict[int, List[Pgto]]:
    idx: Dict[int, List[Pgto]] = defaultdict(list)
    for p in pagamentos:
        idx[p.debito].append(p)           # D = conta do fornecedor
    for lst in idx.values():
        lst.sort(key=lambda x: x.data)
    return idx


def baixar(idx: Dict[int, List[Pgto]], conta_forn: int, data_emissao, valor_parcela: Decimal,
           soma_doc: Decimal, tol: Decimal, numero_doc: str = "", docs_conta: Iterable[str] = ()) -> Optional[Pgto]:
    """Procura pagamento do fornecedor: (1) igual à parcela; (2) igual ao total do documento (pagamento único
    de várias parcelas). No caso 2 o pagamento é consumido parcela a parcela, nunca contado em duplicidade.
    (3) Sem valor igual: pagamento ainda não usado cujo histórico cita o nº do documento (3+ dígitos) - juros,
    desconto ou pagamento parcial. Quem chama deve sinalizar a diferença de valor para conferência.
    `docs_conta` = nºs de documento das parcelas do fornecedor: pagamento que cita OUTRA parcela dele não é
    usado por coincidência de valor (ex.: 2 notas de R$ 175 e o pagamento cita a 5568)."""
    doc = (numero_doc or "").lstrip("0")
    outros = {d.lstrip("0") for d in docs_conta if d} - {doc}
    cands = [p for p in idx.get(conta_forn, []) if p.data >= data_emissao and p.saldo > 0
             and not (p.documentos & outros and doc not in p.documentos)]
    cands.sort(key=lambda p: doc not in p.documentos)    # quem cita o nº do documento vem primeiro
    for p in cands:                                       # (1) pagamento individual
        if p.usado == 0 and abs(p.valor - valor_parcela) <= tol:
            p.usado = p.valor
            return p
    for p in cands:                                       # (2) pagamento agrupado do documento
        if abs(p.valor - soma_doc) <= tol and p.saldo >= valor_parcela - tol:
            p.usado += valor_parcela
            return p
    if len(doc) >= 3:
        for p in cands:                                   # (3) mesmo nº de documento, valor diferente
            if p.usado == 0 and doc in p.documentos:
                p.usado = p.valor
                return p
    return None


# ---------------------------------------------------------------------------------------------
# A5) Gravação segura: backup do arquivo anterior + substituição atômica (sem unlink prévio)
# ---------------------------------------------------------------------------------------------
def salvar_com_backup(gravar, destino: Path, manter: int = 5) -> Optional[Path]:
    """`gravar(tmp)` escreve o novo arquivo em tmp. O anterior vira _backup/<nome>_<data>.ext (edições manuais
    do usuário não se perdem) e só então o novo assume o nome. Mantém os N últimos backups."""
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_name(f"~tmp_{os.getpid()}_{destino.name}")
    bkp = None
    try:
        gravar(tmp)
        if destino.exists():
            pasta_bkp = destino.parent / "_backup"
            pasta_bkp.mkdir(exist_ok=True)
            bkp = pasta_bkp / f"{destino.stem}_{datetime.now():%Y%m%d_%H%M%S}{destino.suffix}"
            shutil.copy2(destino, bkp)                    # PermissionError aqui = arquivo aberto no Excel
        os.replace(tmp, destino)                          # atômico; no Windows falha se estiver aberto
    except PermissionError as exc:
        raise PermissionError(f"'{destino.name}' está aberto no Excel. Feche-o e processe novamente.") from exc
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    antigos = sorted((destino.parent / "_backup").glob(f"{destino.stem}_*{destino.suffix}"))
    for velho in antigos[:-manter]:
        try:
            velho.unlink()
        except OSError:
            pass
    return bkp


# ---------------------------------------------------------------------------------------------
# A6) Trava da base de conhecimento (2 usuários na rede não se sobrescrevem)
# ---------------------------------------------------------------------------------------------
@contextmanager
def trava_base(pasta_base_empresa: Path, espera_max: int = 30, vencimento: int = 600):
    """Lock por arquivo (criação exclusiva é atômica também em SMB). Trava velha (>10 min) é tomada."""
    pasta_base_empresa = Path(pasta_base_empresa)
    pasta_base_empresa.mkdir(parents=True, exist_ok=True)
    lock = pasta_base_empresa / ".base.lock"
    ini = time.time()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.environ.get('USERNAME', '?')}@{os.environ.get('COMPUTERNAME', '?')} {datetime.now():%d/%m/%Y %H:%M:%S}".encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lock.stat().st_mtime > vencimento:
                    lock.unlink()
                    continue
                quem = lock.read_text(errors="replace")
            except OSError:
                quem = "?"
            if time.time() - ini > espera_max:
                raise TimeoutError(f"A base desta empresa está em uso por outra execução ({quem}). Tente em instantes.")
            time.sleep(1)
    try:
        yield
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
