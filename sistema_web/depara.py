"""Edição do De-Para manual pela tela (depara_fornecedores_manual.csv e depara_naturezas_manual.csv).

Os arquivos continuam sendo a fonte que o motor lê (prioridade máxima sobre o aprendizado). Regras da edição:
- a conta precisa existir no plano de contas da empresa e ser analítica (evita erro de digitação);
- não pode haver duas linhas para a mesma chave (fornecedor, ou natureza + fornecedor);
- a gravação usa a mesma trava da base que o processamento usa (nunca grava durante uma execução),
  faz backup do arquivo anterior e só aceita a alteração se ninguém mudou o arquivo desde que a tela foi aberta
  (impressão digital SHA-256); linhas de comentário (#) são preservadas;
- cada inclusão/alteração/exclusão fica registrada com antes e depois (tabela somente-inclusão).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from despesas_auto import base_conhecimento as bc, util
from despesas_auto.seguranca import salvar_com_backup, trava_base

from . import db


class ErroDePara(ValueError):
    pass


@dataclass(frozen=True)
class Definicao:
    chave: str          # FORNECEDORES / NATUREZAS
    arquivo: str
    cabecalho: List[str]
    titulo: str
    tipo_conta: str     # CRÉDITO / DÉBITO


TABELAS: Dict[str, Definicao] = {
    "fornecedores": Definicao("FORNECEDORES", bc.ARQ_FORN_MANUAL, bc.CAB_FORN_MANUAL,
                              "Fornecedor → conta CRÉDITO", "CRÉDITO"),
    "naturezas": Definicao("NATUREZAS", bc.ARQ_NAT_MANUAL, bc.CAB_NAT_MANUAL,
                           "Natureza → conta DÉBITO", "DÉBITO"),
}


def _sha(caminho: Path) -> str:
    return hashlib.sha256(caminho.read_bytes()).hexdigest() if caminho.exists() else ""


@dataclass
class Tabela:
    definicao: Definicao
    caminho: Path
    sha: str
    comentarios: List[List[str]]
    linhas: List[List[str]]   # sempre 4 colunas


def ler(pasta_base: Path, cnpj: str, tabela: str) -> Tabela:
    d = TABELAS[tabela]
    caminho = Path(pasta_base) / cnpj / d.arquivo
    comentarios, linhas = [], []
    if caminho.exists():
        brutas, _ = util.ler_csv(caminho)
        for ln in brutas[1:]:
            if not ln or not any(c.strip() for c in ln):
                continue
            ln = (list(ln) + [""] * 4)[:4]
            (comentarios if ln[0].strip().startswith("#") else linhas).append([c.strip() for c in ln])
    return Tabela(d, caminho, _sha(caminho), comentarios, linhas)


class Plano:
    """Contas da empresa (plano_contas.csv + contas_extra.csv) para validar e descrever."""

    def __init__(self, pasta_base: Path, cnpj: str):
        self.contas: Dict[int, Tuple[str, str, bool]] = {}  # código -> (classificação, descrição, analítica)
        pasta = Path(pasta_base) / cnpj
        for nome, extra in ((bc.ARQ_PLANO, False), (bc.ARQ_EXTRA, True)):
            p = pasta / nome
            if not p.exists():
                continue
            linhas, _ = util.ler_csv(p)
            for ln in linhas[1:]:
                cod = util.codigo_conta(ln[0]) if ln else None
                if not cod or cod in self.contas:
                    continue
                if extra:
                    self.contas[cod] = ("", (ln[1] if len(ln) > 1 else "") + " (fora do balancete)", True)
                elif len(ln) >= 4:
                    self.contas[cod] = (ln[1], ln[2], ln[3] == "S")

    def descricao(self, conta) -> str:
        cod = util.codigo_conta(conta)
        if cod is None or cod not in self.contas:
            return ""
        classif, desc, _ = self.contas[cod]
        return f"{classif} {desc}".strip()

    def validar(self, conta_txt: str, tipo: str) -> int:
        cod = util.codigo_conta(conta_txt)
        if cod is None:
            raise ErroDePara(f"Informe a conta {tipo} (código reduzido, só números).")
        if cod not in self.contas:
            raise ErroDePara(f"A conta {cod} não existe no plano de contas da empresa. Confira o código reduzido "
                             f"(ou processe um Balancete atualizado).")
        if not self.contas[cod][2]:
            raise ErroDePara(f"A conta {cod} ({self.descricao(cod)}) é sintética: use uma conta analítica.")
        return cod


def _documento(txt: str, rotulo: str) -> str:
    """CNPJ (14) ou CPF (11) digitado por inteiro e com dígito verificador válido."""
    digitos = util.so_digitos(txt)
    if len(digitos) not in (11, 14):
        raise ErroDePara(f"{rotulo} inválido: informe 14 dígitos (CNPJ) ou 11 dígitos (CPF).")
    doc, _tipo, alerta = util.norm_documento(digitos)
    if "inválido" in alerta:
        raise ErroDePara(f"{rotulo} inválido: dígito verificador não confere ({util.formata_cnpj(doc)}).")
    return doc


def _normalizar(tabela: str, campos: Dict[str, str], plano: Plano) -> Tuple[List[str], tuple]:
    """Valida e devolve (linha de 4 colunas, chave única)."""
    obs = " ".join((campos.get("observacao") or "").split())[:300]
    if tabela == "fornecedores":
        doc_txt = (campos.get("documento") or "").strip()
        nome = " ".join((campos.get("nome") or "").split())[:120]
        doc = _documento(doc_txt, "CNPJ/CPF") if doc_txt else ""
        if not doc and not nome:
            raise ErroDePara("Informe o CNPJ/CPF do fornecedor (ou, se não houver, o nome).")
        conta = plano.validar(campos.get("conta", ""), "CRÉDITO")
        return [doc, nome, str(conta), obs], (bc.chave_fornecedor(doc, nome),)
    natureza = " ".join((campos.get("natureza") or "").split())[:200]
    if not natureza:
        raise ErroDePara("Informe a natureza (ex.: 04.05.06 - Água e Esgoto).")
    doc_txt = (campos.get("documento") or "").strip()
    doc = _documento(doc_txt, "CNPJ/CPF do fornecedor") if doc_txt else ""
    conta = plano.validar(campos.get("conta", ""), "DÉBITO")
    return [natureza, doc, str(conta), obs], (bc.chave_natureza(natureza), doc or "*")


def _chave_linha(tabela: str, ln: List[str]) -> tuple:
    if tabela == "fornecedores":
        doc = util.norm_documento(ln[0])[0] if ln[0] else ""
        return (bc.chave_fornecedor(doc, ln[1]),)
    doc = util.norm_documento(ln[1])[0] if ln[1] else ""
    return (bc.chave_natureza(ln[0]), doc or "*")


def _como_dict(definicao: Definicao, ln: Optional[List[str]]) -> Optional[dict]:
    return None if ln is None else dict(zip(definicao.cabecalho, ln))


def alterar(con: sqlite3.Connection, pasta_base: Path, cnpj: str, tabela: str, acao: str, sha_tela: str,
            indice: Optional[int], campos: Dict[str, str], nome: str, ip: str,
            agora: Optional[dt.datetime] = None) -> str:
    """acao: INCLUIR | ALTERAR | EXCLUIR. Retorna mensagem de sucesso."""
    if tabela not in TABELAS or acao not in ("INCLUIR", "ALTERAR", "EXCLUIR"):
        raise ErroDePara("Operação inválida.")
    d = TABELAS[tabela]
    pasta_emp = Path(pasta_base) / cnpj
    if not (pasta_emp / bc.ARQ_PLANO).exists():
        raise ErroDePara("Esta empresa ainda não tem base de conhecimento (processe o Balancete primeiro).")
    try:
        with trava_base(pasta_emp, espera_max=5):
            t = ler(pasta_base, cnpj, tabela)
            if t.sha != sha_tela:
                raise ErroDePara("A tabela foi alterada por outra pessoa (ou no Excel) depois que você abriu a tela. "
                                 "Recarregue a página e refaça a alteração.")
            linhas = [list(x) for x in t.linhas]
            antes = depois = None
            if acao in ("ALTERAR", "EXCLUIR"):
                if indice is None or not 0 <= indice < len(linhas):
                    raise ErroDePara("Linha não encontrada. Recarregue a página.")
                antes = linhas[indice]
            if acao == "EXCLUIR":
                del linhas[indice]
            else:
                nova, chave = _normalizar(tabela, campos, Plano(pasta_base, cnpj))
                for i, ln in enumerate(linhas):
                    if (acao == "INCLUIR" or i != indice) and _chave_linha(tabela, ln) == chave:
                        raise ErroDePara(f"Já existe uma linha para esta chave (linha {i + 1}): edite a existente.")
                if acao == "INCLUIR":
                    linhas.append(nova)
                else:
                    if nova == antes:
                        raise ErroDePara("Nada foi alterado.")
                    linhas[indice] = nova
                depois = nova
            salvar_com_backup(lambda tmp: util.gravar_csv(tmp, d.cabecalho, t.comentarios + linhas), t.caminho,
                              manter=20)
            sha_novo = _sha(t.caminho)
            con.execute("INSERT INTO depara_alteracoes (data_hora, nome, ip, cnpj, tabela, acao, antes, depois, "
                        "sha_antes, sha_depois) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (db.agora_txt(agora), nome, ip, cnpj, d.chave, acao,
                         json.dumps(_como_dict(d, antes), ensure_ascii=False) if antes else None,
                         json.dumps(_como_dict(d, depois), ensure_ascii=False) if depois else None,
                         t.sha, sha_novo))
    except TimeoutError as exc:
        raise ErroDePara("Uma execução está usando a base desta empresa agora. Aguarde terminar e tente de novo.") \
            from exc
    except PermissionError as exc:
        raise ErroDePara(f"Não foi possível gravar: {exc}") from exc
    rotulo = {"INCLUIR": "incluída", "ALTERAR": "alterada", "EXCLUIR": "excluída"}[acao]
    return f"Linha {rotulo}. Vale a partir da próxima execução."
