"""Execuções da automação: recebe os arquivos, analisa, processa em fila e versiona por competência.

Cada execução tem a sua pasta (dados_sistema/execucoes/<id>/entrada e /saida). O motor despesas_auto é chamado
sem alteração: inventariar(pasta de entrada) + processar(..., pasta_saida=<pasta da execução>/saida).
Processamento em fila única (1 por vez): a base de conhecimento nunca é gravada por duas execuções ao mesmo tempo.
Reprocessar uma competência cria uma nova versão; nada é sobrescrito.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import re
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from despesas_auto import VERSAO, pipeline, regras, util

from . import db, despesas_dados

EXTENSOES = {".xls", ".xlsx", ".xlsm", ".xlsb", ".ods", ".csv", ".txt"}
STATUS_ROTULO = {"ANALISADO": "Aguardando geração", "FILA": "Na fila", "PROCESSANDO": "Processando",
                 "CONCLUIDO": "Concluída", "ERRO": "Erro"}
ACAO_ROTULO = {"ARQUIVOS_ENVIADOS": "Arquivos enviados", "GERACAO_SOLICITADA": "Geração solicitada",
               "EXECUCAO_CONCLUIDA": "Execução concluída", "EXECUCAO_ERRO": "Execução com erro",
               "DOWNLOAD": "Download"}
OPCOES = (  # (campo de regras.Opcoes, texto da tela) - mesmas opções do app de mesa
    ("segregar_fiscal", "Segregar parcelas cuja NF já está nas Entradas (Fiscal) - evita despesa em duplicidade"),
    ("segregar_lancados", "Segregar parcelas que já existem nos Lançamentos do ERP - evita reimportação"),
    ("manter_preenchidos", "Manter DÉBITO/CRÉDITO já digitados na planilha (não recalcular)"),
    ("credito_banco_sem_fornecedor", "Sem conta de fornecedor: creditar o banco do pagamento (marca para revisão)"),
)
log = logging.getLogger("sistema_web")


class ErroEnvio(ValueError):
    pass


# ---------------------------------------------------------------------------- utilidades
_PROIBIDOS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def nome_seguro(nome: str) -> str:
    """Mantém acentos (Lançamentos.xls), remove caminho e caracteres inválidos no Windows."""
    nome = (nome or "").replace("\\", "/").split("/")[-1]
    nome = _PROIBIDOS.sub("_", nome).strip(" .")
    return nome[:150] or "arquivo"


def sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for bloco in iter(lambda: f.read(1024 * 1024), b""):
            h.update(bloco)
    return h.hexdigest()


def dinheiro(valor) -> str:
    return str(Decimal(str(valor or 0)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def ordenar_comps(comps: Iterable[str]) -> List[str]:
    return sorted(set(comps), key=util.comp_para_pasta)


def registrar_evento(con: sqlite3.Connection, acao: str, nome: Optional[str], ip: Optional[str],
                     execucao_id: Optional[int] = None, detalhe: str = "", agora: Optional[dt.datetime] = None):
    con.execute("INSERT INTO eventos (data_hora, nome, ip, acao, execucao_id, detalhe) VALUES (?, ?, ?, ?, ?, ?)",
                (db.agora_txt(agora), nome, ip, acao, execucao_id, detalhe))


def _descrever(a) -> dict:
    if a.tipo == "DESPESAS":
        d = a.dados
        det = f"{len(d.linhas)} linhas | colunas DÉBITO/CRÉDITO: " + ("sim" if d.idx("DEBITO") is not None else "não")
    elif a.tipo == "IGNORADO":
        det = a.motivo
    else:
        det = f"{len(a.dados) if a.dados is not None else 0} registros"
    return {"arquivo": a.caminho.name, "tipo": a.tipo, "empresa": a.cabecalho.empresa or "",
            "cnpj": util.formata_cnpj(a.cabecalho.cnpj) if a.cabecalho.cnpj else "",
            "periodo": a.cabecalho.periodo_txt or "", "detalhe": det}


# ---------------------------------------------------------------------------- serviço
class Execucoes:
    def __init__(self, caminho_db: Path, pasta_dados: Path, pasta_base: Path, modelo: Path,
                 relogio: Callable[[], dt.datetime] = dt.datetime.now, sincrono: bool = False):
        self.caminho_db = caminho_db
        self.pasta = pasta_dados / "execucoes"
        self.pasta_base = pasta_base
        self.modelo = modelo
        self.agora = relogio
        self.sincrono = sincrono  # testes: processa na própria requisição
        self._fila = ThreadPoolExecutor(max_workers=1, thread_name_prefix="despesas9-execucao")
        self._progresso: Dict[int, Tuple[str, float]] = {}
        self._trava = threading.Lock()

    def pasta_execucao(self, execucao_id: int) -> Path:
        return self.pasta / f"{execucao_id:06d}"

    def progresso(self, execucao_id: int) -> Tuple[str, float]:
        with self._trava:
            return self._progresso.get(execucao_id, ("Aguardando a vez na fila ...", 0.0))

    def recuperar_interrompidas(self) -> int:
        """Ao iniciar o servidor: execuções que estavam na fila/processando foram interrompidas."""
        con = db.conectar(self.caminho_db)
        try:
            cur = con.execute("UPDATE execucoes SET status = 'ERRO', concluido_em = ?, mensagem = ? "
                              "WHERE status IN ('FILA', 'PROCESSANDO')",
                              (db.agora_txt(self.agora()), "Execução interrompida: o sistema foi desligado durante "
                               "o processamento. Gere novamente."))
            return cur.rowcount
        finally:
            con.close()

    # ------------------------------------------------------------------ 1. receber e analisar
    def criar(self, con: sqlite3.Connection, arquivos: List, nome: str, ip: str) -> int:
        """arquivos: objetos com .filename e .save(caminho) (FileStorage do Flask)."""
        validos = [f for f in arquivos if f and f.filename]
        if not validos:
            raise ErroEnvio("Selecione os relatórios do ERP (e, se houver, a planilha Despesas) para enviar.")
        recusados = [f.filename for f in validos if Path(nome_seguro(f.filename)).suffix.lower() not in EXTENSOES]
        if recusados:
            raise ErroEnvio("Tipo de arquivo não aceito: " + ", ".join(recusados)
                            + ". Envie planilhas (.xls, .xlsx, .xlsm, .xlsb, .ods, .csv ou .txt).")
        cur = con.execute("INSERT INTO execucoes (criado_em, nome, ip, status, versao_motor) VALUES (?, ?, ?, ?, ?)",
                          (db.agora_txt(self.agora()), nome, ip, "RECEBENDO", VERSAO))
        eid = cur.lastrowid
        entrada = self.pasta_execucao(eid) / "entrada"
        entrada.mkdir(parents=True, exist_ok=True)
        usados = set()
        for f in validos:
            nome_arq = nome_seguro(f.filename)
            base, ext = Path(nome_arq).stem, Path(nome_arq).suffix
            n = 2
            while nome_arq.lower() in usados:
                nome_arq = f"{base} ({n}){ext}"
                n += 1
            usados.add(nome_arq.lower())
            destino = entrada / nome_arq
            f.save(str(destino))
            con.execute("INSERT INTO execucao_arquivos (execucao_id, papel, nome, caminho, tamanho, sha256) "
                        "VALUES (?, 'ENTRADA', ?, ?, ?, ?)",
                        (eid, nome_arq, f"entrada/{nome_arq}", destino.stat().st_size, sha256(destino)))
        registrar_evento(con, "ARQUIVOS_ENVIADOS", nome, ip, eid, f"{len(validos)} arquivo(s)", self.agora())
        self._analisar(con, eid)
        return eid

    def _analisar(self, con: sqlite3.Connection, eid: int) -> None:
        entrada = self.pasta_execucao(eid) / "entrada"
        try:
            inv = pipeline.inventariar(entrada)
            arquivos = [_descrever(a) for a in inv.arquivos]
            for a in inv.arquivos:
                con.execute("UPDATE execucao_arquivos SET tipo = ? WHERE execucao_id = ? AND papel = 'ENTRADA' "
                            "AND nome = ? AND tipo IS NULL", (a.tipo, eid, a.caminho.name))
            empresas = dict(inv.empresas)
            for c, n in pipeline.empresas_na_base(self.pasta_base).items():
                empresas.setdefault(c, n)
            analise = {"arquivos": arquivos, "empresas": empresas, "empresas_nos_arquivos": list(inv.empresas),
                       "competencias": inv.competencias,
                       "modo": "PREENCHIDA" if inv.por_tipo("DESPESAS") else "MONTAGEM"}
            con.execute("UPDATE execucoes SET status = 'ANALISADO', analise = ? WHERE id = ?",
                        (json.dumps(analise, ensure_ascii=False), eid))
        except Exception as exc:  # noqa: BLE001 - mensagem amigável na tela, detalhe no log técnico
            con.execute("UPDATE execucoes SET status = 'ERRO', mensagem = ?, concluido_em = ? WHERE id = ?",
                        (pipeline.mensagem_amigavel(exc), db.agora_txt(self.agora()), eid))

    # ------------------------------------------------------------------ 2. gerar (fila)
    def enfileirar(self, con: sqlite3.Connection, eid: int, cnpj: str, competencias: List[str],
                   opcoes: Dict[str, bool], nome: str, ip: str) -> None:
        exe = con.execute("SELECT * FROM execucoes WHERE id = ?", (eid,)).fetchone()
        if exe is None or exe["status"] != "ANALISADO":
            raise ErroEnvio("Esta execução não está aguardando geração.")
        analise = json.loads(exe["analise"])
        cnpj = util.so_digitos(cnpj)
        if cnpj not in analise["empresas"]:
            raise ErroEnvio("Selecione a empresa.")
        if not competencias:
            raise ErroEnvio("Selecione ao menos uma competência.")
        invalidas = set(competencias) - set(analise["competencias"])
        if invalidas:
            raise ErroEnvio("Competência não encontrada nos arquivos: " + ", ".join(sorted(invalidas)))
        fechadas = [c for c in competencias if despesas_dados.competencia_fechada(con, cnpj, f"{c[3:]}-{c[:2]}")]
        if fechadas:   # trava de competência (Conciliação de Despesas)
            raise ErroEnvio("Competência fechada: " + ", ".join(sorted(fechadas)) + ". Reabra a competência em "
                            "Conciliação de Despesas > Linhas (com motivo) para gerar de novo.")
        cur = con.execute("UPDATE execucoes SET status = 'FILA', cnpj = ?, competencias = ?, opcoes = ?, "
                          "processado_por = ? WHERE id = ? AND status = 'ANALISADO'",
                          (cnpj, json.dumps(ordenar_comps(competencias)), json.dumps(opcoes), nome, eid))
        if cur.rowcount != 1:  # dois cliques / duas pessoas ao mesmo tempo
            raise ErroEnvio("Esta execução já foi enviada para processamento.")
        registrar_evento(con, "GERACAO_SOLICITADA", nome, ip, eid,
                         f"CNPJ {util.formata_cnpj(cnpj)} | {', '.join(ordenar_comps(competencias))}", self.agora())
        with self._trava:
            self._progresso[eid] = ("Aguardando a vez na fila ...", 0.0)
        if self.sincrono:
            self._processar(eid)
        else:
            self._fila.submit(self._processar, eid)

    def _processar(self, eid: int) -> None:
        con = db.conectar(self.caminho_db)
        try:
            exe = con.execute("SELECT * FROM execucoes WHERE id = ?", (eid,)).fetchone()
            con.execute("UPDATE execucoes SET status = 'PROCESSANDO', iniciado_em = ? WHERE id = ?",
                        (db.agora_txt(self.agora()), eid))
            pasta = self.pasta_execucao(eid)

            def progresso(msg, frac=None):
                with self._trava:
                    anterior = self._progresso.get(eid, ("", 0.0))[1]
                    self._progresso[eid] = (msg, anterior if frac is None else frac)

            try:
                inv = pipeline.inventariar(pasta / "entrada", progresso)
                op = regras.Opcoes(**json.loads(exe["opcoes"]))
                res = pipeline.processar(inv, pasta / "saida", self.pasta_base, self.modelo, exe["cnpj"],
                                         json.loads(exe["competencias"]), op, progresso)
            except Exception as exc:  # noqa: BLE001
                msg = pipeline.mensagem_amigavel(exc)
                con.execute("UPDATE execucoes SET status = 'ERRO', mensagem = ?, concluido_em = ? WHERE id = ?",
                            (msg, db.agora_txt(self.agora()), eid))
                registrar_evento(con, "EXECUCAO_ERRO", exe["processado_por"], None, eid, msg[:500], self.agora())
                return
            self._registrar_resultado(con, eid, exe, inv, res)
        except Exception:  # noqa: BLE001 - falha do próprio sistema (banco, disco): não derruba a fila
            log.exception("Falha ao registrar a execução %s", eid)
            try:
                con.execute("UPDATE execucoes SET status = 'ERRO', mensagem = ?, concluido_em = ? WHERE id = ?",
                            ("Erro inesperado ao registrar o resultado. Detalhes no log técnico.",
                             db.agora_txt(self.agora()), eid))
            except sqlite3.Error:
                pass
        finally:
            con.close()
            with self._trava:
                self._progresso.pop(eid, None)

    def _registrar_resultado(self, con, eid, exe, inv, res) -> None:
        pasta = self.pasta_execucao(eid)
        modo = "PREENCHIDA" if inv.por_tipo("DESPESAS") else "MONTAGEM"
        con.execute("BEGIN IMMEDIATE")
        try:
            for arq in sorted((pasta / "saida").rglob("*")):
                if arq.is_file():
                    rel = arq.relative_to(pasta).as_posix()
                    comp = arq.parent.name if re.fullmatch(r"\d{4}-\d{2}", arq.parent.name) else None
                    con.execute("INSERT INTO execucao_arquivos (execucao_id, papel, nome, caminho, tamanho, sha256, "
                                "tipo) VALUES (?, 'SAIDA', ?, ?, ?, ?, ?)",
                                (eid, arq.name, rel, arq.stat().st_size, sha256(arq), comp))
            for c in res.competencias:
                versao = con.execute("SELECT COALESCE(MAX(versao), 0) + 1 v FROM execucao_competencias "
                                     "WHERE cnpj = ? AND competencia = ?", (res.cnpj, c.competencia)).fetchone()["v"]
                con.execute("UPDATE execucao_competencias SET vigente = 0 WHERE cnpj = ? AND competencia = ?",
                            (res.cnpj, c.competencia))
                con.execute("INSERT INTO execucao_competencias (execucao_id, cnpj, competencia, versao, vigente, modo, "
                            "linhas, importar, segregadas, ok, revisar, pendente, total_origem, total_importar, "
                            "total_segregado, batimento_ok) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (eid, res.cnpj, c.competencia, versao, modo, c.linhas, c.importar, c.segregadas, c.ok,
                             c.revisar, c.pendente, dinheiro(c.total_origem), dinheiro(c.total_importar),
                             dinheiro(c.total_segregado), int(c.batimento_ok)))
            con.execute("INSERT OR IGNORE INTO empresas (cnpj, nome) VALUES (?, ?)", (res.cnpj, res.empresa or res.cnpj))
            res.avisos += self._gravar_dados(con, eid, pasta, inv, res)
            con.execute("UPDATE execucoes SET status = 'CONCLUIDO', avisos = ?, concluido_em = ? WHERE id = ?",
                        (json.dumps(res.avisos, ensure_ascii=False), db.agora_txt(self.agora()), eid))
            registrar_evento(con, "EXECUCAO_CONCLUIDA", exe["processado_por"], None, eid,
                             "; ".join(f"{c.competencia}: {c.linhas} linhas" for c in res.competencias), self.agora())
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

    def _gravar_dados(self, con, eid, pasta, inv, res) -> List[str]:
        """Conciliação de Despesas no banco: lançamentos e linhas com carga incremental (novos/atualizados/mantidos) e
        conciliação com o movimento bancário já importado. Falha aqui não perde a execução (vira aviso)."""
        con.execute("SAVEPOINT dados_despesas")
        try:
            lanc = [a for a in inv.por_tipo("LANCAMENTOS") if a.cabecalho.cnpj in (None, "", res.cnpj)]
            sl = despesas_dados.importar_lancamentos(con, res.cnpj, lanc, self.agora())
            avisos = [f"Lançamentos no sistema: {sl['novos']} novos adicionados, {sl['atualizados']} atualizados, "
                      f"{sl['mantidos']} mantidos" + (f", {sl['bloqueados']} em competência fechada (ignorados)"
                                                     if sl["bloqueados"] else "")]
            for c in res.competencias:
                comp = f"{c.competencia[3:]}-{c.competencia[:2]}"
                s = despesas_dados.gravar_linhas_execucao(con, eid, res.cnpj, pasta / "saida" / res.cnpj / comp, comp,
                                                         self.agora())
                k = despesas_dados.conciliar(con, res.cnpj, comp)
                avisos.append(f"Linhas {c.competencia}: {s['novos']} novas adicionadas, {s['atualizados']} atualizadas, "
                              f"{s['mantidos']} mantidas; conciliação: {k['casados']} pagamento(s) casado(s)")
            con.execute("RELEASE dados_despesas")
            return avisos
        except Exception as exc:  # noqa: BLE001
            con.execute("ROLLBACK TO dados_despesas")
            con.execute("RELEASE dados_despesas")
            log.exception("Falha ao gravar as linhas da execução %s", eid)
            return [f"Linhas não gravadas no sistema ({exc}); a planilha gerada não foi afetada."]

    # ------------------------------------------------------------------ consultas
    def versoes_existentes(self, con: sqlite3.Connection, cnpj: str, comps: Iterable[str]) -> Dict[str, int]:
        out = {}
        for comp in comps:
            v = con.execute("SELECT MAX(versao) v FROM execucao_competencias WHERE cnpj = ? AND competencia = ?",
                            (cnpj, comp)).fetchone()["v"]
            if v:
                out[comp] = v
        return out

    def caminho_arquivo(self, eid: int, caminho_rel: str) -> Path:
        pasta = self.pasta_execucao(eid).resolve()
        alvo = (pasta / caminho_rel).resolve()
        if pasta not in alvo.parents:
            raise PermissionError("caminho fora da pasta da execução")
        return alvo

    def desligar(self) -> None:
        self._fila.shutdown(wait=False, cancel_futures=True)
