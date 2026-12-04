"""Aba Análise (04/12/2026, pedido do usuário; só Admin): gravação, natureza das contas, indicadores e alertas.

Decisões do usuário (04/12/2026): base PRÓPRIA (tabelas analise_*) e gravada; reenvio mescla sem duplicar; visão
consolidada de várias empresas; cada empresa tem o seu plano de contas; divergência entre fontes vira ALERTA (nenhuma
fonte prevalece); na tela com impressão em PDF. A critério do Claude (registrado no CLAUDE.md): natureza normalizada
pelo ancestral mais próximo com palavra-chave (Admin corrige), granularidade mensal, KPIs e os 4 tipos de alerta.

Convenções: valores em CENTAVOS inteiros; movimento de conta = débito positivo, crédito negativo (como o saldo do
Balancete do ERP, em que o credor aparece negativo); tolerância de R$ 0,02 (arredondamento).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Optional, Tuple

from despesas_auto import util

from .analise_leitores import ErroAnalise, Leitura, TIPOS

TOLERANCIA = 2   # centavos
NATUREZAS = {"ATIVO": "Ativo", "PASSIVO": "Passivo", "PL": "Patrimônio líquido", "RECEITA": "Receita",
             "CUSTO": "Custo", "DESPESA": "Despesa", "APURACAO": "Apuração", "NAO_CLASSIFICADA": "Não classificada"}
FONTES_LANC = ("RAZAO", "LANCAMENTOS")
FONTES_EXTRATO = ("EXTRATO_OFX", "EXTRATO", "MOVIMENTO")
FONTES = {"RAZAO": "Razão", "LANCAMENTOS": "Lançamentos", "BALANCETE": "Balancete", "EXTRATO_OFX": "Extrato (OFX)",
          "EXTRATO": "Extrato (planilha)", "MOVIMENTO": "Movimento financeiro"}
LIMITE_DETALHES = 8


def _hash(*partes) -> str:
    return hashlib.sha1("|".join("" if p is None else str(p) for p in partes).encode("utf-8")).hexdigest()


def _agora(momento: Optional[dt.datetime]) -> str:
    return (momento or dt.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")


def doc(empresa: str) -> str:
    return empresa.split("#")[0]


# ================================================================================================ natureza
def _categorias(descricao: str) -> set:
    cats = set()
    for t in util.norm_txt(descricao).split():
        if t.startswith("CUSTO"):
            cats.add("CUSTO")
        elif t.startswith("DESPES"):
            cats.add("DESPESA")
        elif t.startswith("RECEIT"):
            cats.add("RECEITA")
        elif t.startswith("PATRIMONI"):
            cats.add("PL")
        elif t.startswith("PASSIV"):
            cats.add("PASSIVO")
        elif t in ("ATIVO", "ATIVOS"):
            cats.add("ATIVO")
        elif t.startswith("APURAC"):
            cats.add("APURACAO")
    return cats


def _ancestrais(classif: str) -> List[str]:
    partes = classif.split(".")
    return [".".join(partes[:i]) for i in range(len(partes), 0, -1)]


def naturezas(contas: Iterable[Tuple[str, str]]) -> Dict[str, str]:
    """{classificacao: natureza} pelo ancestral mais próximo (incluída a própria conta) com UMA palavra-chave.
    'Custos e despesas' (as duas) é ambíguo: sobe; sem nada mais específico, fica DESPESA."""
    desc = {c: d for c, d in contas}
    out = {}
    patrimonial = {"ATIVO", "PASSIVO", "PL"}
    for classif in desc:
        # O grupo de 1º nível manda: sob ATIVO tudo é Ativo ('Despesas pagas antecipadamente' é ativo); sob PASSIVO só
        # Passivo ou PL ('Receitas diferidas' é passivo); fora deles, palavras patrimoniais são ignoradas.
        topo = _categorias(desc.get(classif.split(".")[0], ""))
        if topo == {"ATIVO"}:
            out[classif] = "ATIVO"
            continue
        permitidas = {"PASSIVO", "PL"} if topo == {"PASSIVO"} else None
        achada, ambigua = None, None
        for anc in _ancestrais(classif):
            cats = _categorias(desc.get(anc, ""))
            cats = (cats & permitidas) if permitidas else (cats - patrimonial if topo and not topo & patrimonial else cats)
            if len(cats) == 1:
                achada = next(iter(cats))
                break
            if cats == {"CUSTO", "DESPESA"} and ambigua is None:
                ambigua = "DESPESA"
        out[classif] = achada or ambigua or "NAO_CLASSIFICADA"
    return out


def _disponivel(contas: Dict[int, Dict[str, Any]]) -> set:
    """Contas ANALÍTICAS sob um grupo 'Disponível' / 'Disponibilidades' / 'Caixa e equivalentes' (natureza Ativo)."""
    grupos = {c["classificacao"] for c in contas.values()
              if any(t.startswith("DISPONI") for t in util.norm_txt(c["descricao"]).split())
              or "CAIXA E EQUIVALENTES" in util.norm_txt(c["descricao"])}
    return {cod for cod, c in contas.items()
            if c["analitica"] and c["natureza"] == "ATIVO" and any(a in grupos for a in _ancestrais(c["classificacao"]))}


def recalcular_naturezas(con: sqlite3.Connection, empresa: str) -> None:
    linhas = con.execute("SELECT codigo, classificacao, descricao FROM analise_contas WHERE empresa = ?",
                         (empresa,)).fetchall()
    nat = naturezas((r["classificacao"], r["descricao"]) for r in linhas)
    for r in linhas:
        con.execute("UPDATE analise_contas SET natureza = ? WHERE empresa = ? AND codigo = ? AND natureza <> ?",
                    (nat[r["classificacao"]], empresa, r["codigo"], nat[r["classificacao"]]))


def contas_empresa(con: sqlite3.Connection, empresa: str) -> Dict[int, Dict[str, Any]]:
    return {r["codigo"]: {"classificacao": r["classificacao"], "descricao": r["descricao"],
                          "analitica": bool(r["analitica"]), "natureza": r["natureza_manual"] or r["natureza"],
                          "manual": bool(r["natureza_manual"])}
            for r in con.execute("SELECT * FROM analise_contas WHERE empresa = ?", (empresa,))}


def corrigir_natureza(con: sqlite3.Connection, empresa: str, codigo: int, natureza: str, quem: str,
                      agora: Optional[dt.datetime] = None) -> None:
    if natureza and natureza not in NATUREZAS:
        raise ErroAnalise("Natureza inválida.")
    r = con.execute("SELECT 1 FROM analise_contas WHERE empresa = ? AND codigo = ?", (empresa, codigo)).fetchone()
    if r is None:
        raise ErroAnalise("Conta não encontrada no plano importado desta empresa.")
    con.execute("UPDATE analise_contas SET natureza_manual = ?, manual_por = ?, manual_em = ? "
                "WHERE empresa = ? AND codigo = ?",
                (natureza or None, quem if natureza else None, _agora(agora) if natureza else None, empresa, codigo))


# ================================================================================================ contas bancárias
def contas_bancarias(con: sqlite3.Connection, empresas: Optional[List[str]] = None) -> List[sqlite3.Row]:
    sql = ("SELECT b.*, e.nome AS empresa_nome, (SELECT COUNT(*) FROM analise_extrato x WHERE x.conta_bancaria_id = "
           "b.id) AS transacoes FROM analise_contas_bancarias b JOIN empresas e ON e.cnpj = b.empresa")
    args: list = []
    if empresas is not None:
        sql += f" WHERE b.empresa IN ({','.join('?' * len(empresas))})" if empresas else " WHERE 0"
        args = list(empresas)
    return con.execute(sql + " ORDER BY e.nome, b.apelido COLLATE NOCASE", args).fetchall()


def _conta_bancaria(con, empresa: str, apelido: str, quem: str, agora: str, banco="", agencia="", conta="") -> int:
    apelido = (apelido or "").strip()[:80]
    if not apelido:
        raise ErroAnalise("Informe a conta bancária do extrato.")
    if conta:
        r = con.execute("SELECT id FROM analise_contas_bancarias WHERE empresa = ? AND COALESCE(banco, '') = ? "
                        "AND COALESCE(agencia, '') = ? AND conta = ?", (empresa, banco, agencia, conta)).fetchone()
        if r:
            return r["id"]
    r = con.execute("SELECT id FROM analise_contas_bancarias WHERE empresa = ? AND apelido = ? COLLATE NOCASE",
                    (empresa, apelido)).fetchone()
    if r:
        return r["id"]
    return con.execute("INSERT INTO analise_contas_bancarias (empresa, apelido, banco, agencia, conta, criado_em, "
                       "criado_por) VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (empresa, apelido, banco or None, agencia or None, conta or None, agora, quem)).lastrowid


def apelido_ofx(cb: Dict[str, str]) -> str:
    partes = [f"Banco {cb['banco']}" if cb.get("banco") else "", f"ag. {cb['agencia']}" if cb.get("agencia") else "",
              f"c/c {cb['conta']}" if cb.get("conta") else ""]
    return " ".join(p for p in partes if p) or "Conta do OFX"


def ligar_conta_contabil(con: sqlite3.Connection, banco_id: int, codigo: Optional[int]) -> sqlite3.Row:
    b = con.execute("SELECT * FROM analise_contas_bancarias WHERE id = ?", (banco_id,)).fetchone()
    if b is None:
        raise ErroAnalise("Conta bancária não encontrada.")
    if codigo:
        c = con.execute("SELECT analitica FROM analise_contas WHERE empresa = ? AND codigo = ?",
                        (b["empresa"], codigo)).fetchone()
        if c is None:
            raise ErroAnalise(f"A conta {codigo} não existe no plano importado desta empresa (envie o Balancete).")
        if not c["analitica"]:
            raise ErroAnalise(f"A conta {codigo} é sintética: escolha uma conta analítica.")
    con.execute("UPDATE analise_contas_bancarias SET conta_contabil = ? WHERE id = ?", (codigo or None, banco_id))
    return b


# ================================================================================================ importação
def precisa_conta(leitura: Leitura) -> bool:
    return leitura.tipo == "EXTRATO"


def importar(con: sqlite3.Connection, empresa: str, nome: str, conteudo: bytes, lt: Leitura, quem: str,
             agora: Optional[dt.datetime] = None, apelido_conta: str = "") -> Dict[str, Any]:
    """Grava a leitura (chamar dentro de BEGIN IMMEDIATE). Devolve o resumo da importação."""
    if lt.tipo not in TIPOS:
        raise ErroAnalise("Tipo de arquivo não reconhecido.")
    if lt.cnpj and lt.cnpj != doc(empresa):
        raise ErroAnalise(f"Este arquivo é de outra empresa (CNPJ {util.formata_cnpj(lt.cnpj)}); a empresa escolhida "
                          f"é {util.formata_cnpj(doc(empresa)) if len(doc(empresa)) == 14 else doc(empresa)}.")
    momento = _agora(agora)
    sha = hashlib.sha256(conteudo).hexdigest()
    anterior = con.execute("SELECT em FROM analise_importacoes WHERE empresa = ? AND sha256 = ? AND desfeita_em IS NULL "
                           "ORDER BY id DESC LIMIT 1", (empresa, sha)).fetchone()
    avisos = list(lt.avisos)
    if anterior:
        avisos.append(f"Este mesmo arquivo já foi importado em {anterior['em'][8:10]}/{anterior['em'][5:7]}/"
                      f"{anterior['em'][:4]}: nada foi duplicado.")
    cb_id = None
    if lt.tipo == "EXTRATO_OFX":
        cb_id = _conta_bancaria(con, empresa, apelido_ofx(lt.conta_bancaria), quem, momento, **lt.conta_bancaria)
    elif lt.tipo == "EXTRATO":
        cb_id = _conta_bancaria(con, empresa, apelido_conta, quem, momento)
    novos = atualizados = mantidos = 0
    acoes: List[Tuple[str, tuple]] = []      # (sql, args) com '?IMP' trocado pelo id da importação
    itens: List[Tuple[str, str, Optional[str]]] = []   # (tabela, chave, anterior): tudo o que o arquivo trouxe

    if lt.contas:
        existentes = {r["codigo"]: r for r in con.execute("SELECT * FROM analise_contas WHERE empresa = ?", (empresa,))}
        for c in lt.contas:
            r = existentes.get(c["codigo"])
            itens.append(("C", f"{empresa}|{c['codigo']}", None))
            if r is None:
                acoes.append(("INSERT INTO analise_contas (empresa, codigo, classificacao, descricao, analitica, "
                              "natureza, importacao_id) VALUES (?, ?, ?, ?, ?, 'NAO_CLASSIFICADA', ?IMP)",
                              (empresa, c["codigo"], c["classificacao"], c["descricao"], int(c["analitica"]))))
                if lt.tipo == "PLANO":
                    novos += 1
            elif (r["classificacao"], r["descricao"], r["analitica"]) != (c["classificacao"], c["descricao"],
                                                                           int(c["analitica"])):
                acoes.append(("UPDATE analise_contas SET classificacao = ?, descricao = ?, analitica = ? "
                              "WHERE empresa = ? AND codigo = ?",
                              (c["classificacao"], c["descricao"], int(c["analitica"]), empresa, c["codigo"])))
                if lt.tipo == "PLANO":
                    atualizados += 1
            elif lt.tipo == "PLANO":
                mantidos += 1

    if lt.saldos:
        ini, fim = lt.periodo_ini, lt.periodo_fim
        existentes = {r["codigo"]: r for r in con.execute(
            "SELECT * FROM analise_saldos WHERE empresa = ? AND periodo_ini = ? AND periodo_fim = ?", (empresa, ini, fim))}
        for s in lt.saldos:
            r = existentes.get(s["codigo"])
            valores = (s["anterior"], s["debito"], s["credito"], s["atual"])
            chave_s = f"{empresa}|{ini}|{fim}|{s['codigo']}"
            if r is None:
                itens.append(("S", chave_s, None))
                acoes.append(("INSERT INTO analise_saldos (empresa, periodo_ini, periodo_fim, codigo, anterior, debito, "
                              "credito, atual, importacao_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?IMP)",
                              (empresa, ini, fim, s["codigo"], *valores)))
                novos += 1
            elif (r["anterior"], r["debito"], r["credito"], r["atual"]) != valores:
                itens.append(("S", chave_s, json.dumps({k: r[k] for k in ("anterior", "debito", "credito", "atual",
                                                                          "importacao_id")})))
                acoes.append(("UPDATE analise_saldos SET anterior = ?, debito = ?, credito = ?, atual = ?, "
                              "importacao_id = ?IMP WHERE id = ?", (*valores, r["id"])))
                atualizados += 1
            else:
                itens.append(("S", chave_s, None))
                mantidos += 1

    if lt.lancamentos:
        ocorr: Dict[tuple, int] = defaultdict(int)
        for l in lt.lancamentos:
            base = (doc(empresa), l["data"], l["debito"], l["credito"], l["valor"])
            ocorr[base] += 1
            chave = _hash("LANC", empresa, *base[1:], ocorr[base])
            itens.append(("L", chave, None))
            r = con.execute("SELECT id, numero, historico FROM analise_lancamentos WHERE chave = ?", (chave,)).fetchone()
            if r is None:
                if anterior and l["valor"] < 0 and con.execute(
                    "SELECT 1 FROM analise_lancamentos WHERE empresa = ? AND data = ? AND debito = ? AND credito = ? "
                    "AND valor = ? LIMIT 1", (empresa, l["data"], l["debito"], l["credito"], -l["valor"]),
                ).fetchone():
                    raise ErroAnalise("Este arquivo contém estornos com sinal que podem já estar gravados sem o sinal. "
                                     "Confira as importações antigas que trouxeram esses lançamentos antes de reenviar.")
                acoes.append(("INSERT INTO analise_lancamentos (empresa, competencia, data, numero, debito, credito, "
                              "valor, historico, fonte, importacao_id, chave) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?IMP, ?)",
                              (empresa, l["data"][:7], l["data"], l["numero"] or None, l["debito"], l["credito"],
                               l["valor"], l["historico"], lt.tipo, chave)))
                novos += 1
            elif (l["numero"] and not r["numero"]) or (l["historico"] and l["historico"] != (r["historico"] or "")):
                acoes.append(("UPDATE analise_lancamentos SET numero = COALESCE(?, numero), historico = ? WHERE id = ?",
                              (l["numero"] or None, l["historico"] or r["historico"], r["id"])))
                atualizados += 1
            else:
                mantidos += 1

    if lt.extrato:
        ids_conta: Dict[str, int] = {}
        ocorr = defaultdict(int)
        for x in lt.extrato:
            if lt.tipo == "MOVIMENTO":
                nome_conta = x.get("conta") or "Sem banco"
                if nome_conta not in ids_conta:
                    ids_conta[nome_conta] = _conta_bancaria(con, empresa, nome_conta, quem, momento)
                conta_id = ids_conta[nome_conta]
            else:
                conta_id = cb_id
            if x.get("fitid"):
                chave = _hash("EXT", empresa, conta_id, "FITID", x["fitid"])
            else:
                base = (conta_id, x["data"], x["valor"], util.norm_txt(x["descricao"]), x["documento"])
                ocorr[base] += 1
                chave = _hash("EXT", empresa, *base, ocorr[base])
            itens.append(("X", chave, None))
            r = con.execute("SELECT 1 FROM analise_extrato WHERE chave = ?", (chave,)).fetchone()
            if r is None:
                acoes.append(("INSERT INTO analise_extrato (empresa, conta_bancaria_id, competencia, data, valor, "
                              "descricao, documento, fitid, fonte, importacao_id, chave) "
                              "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?IMP, ?)",
                              (empresa, conta_id, x["data"][:7], x["data"], x["valor"], x["descricao"],
                               x["documento"] or None, x.get("fitid") or None, lt.tipo, chave)))
                novos += 1
            else:
                mantidos += 1

    imp_id = con.execute(
        "INSERT INTO analise_importacoes (empresa, arquivo, sha256, tamanho, tipo, periodo_ini, periodo_fim, novos, "
        "atualizados, mantidos, avisos, conta_bancaria_id, por, em) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (empresa, nome[:200], sha, len(conteudo), lt.tipo, lt.periodo_ini, lt.periodo_fim, novos, atualizados,
         mantidos, json.dumps(avisos, ensure_ascii=False) if avisos else None, cb_id, quem, momento)).lastrowid
    for sql, args in acoes:
        if "?IMP" in sql:
            sql = sql.replace("?IMP", str(int(imp_id)))
        con.execute(sql, args)
    con.executemany("INSERT OR IGNORE INTO analise_importacao_itens (importacao_id, tabela, chave, anterior) "
                    "VALUES (?, ?, ?, ?)", ((imp_id, t, k, a) for t, k, a in itens))
    if lt.contas:
        recalcular_naturezas(con, empresa)
    return {"id": imp_id, "tipo": lt.tipo, "tipo_rotulo": TIPOS[lt.tipo], "periodo_ini": lt.periodo_ini,
            "periodo_fim": lt.periodo_fim, "novos": novos, "atualizados": atualizados, "mantidos": mantidos,
            "avisos": avisos, "contas_plano": len(lt.contas)}


def desfazer(con: sqlite3.Connection, imp_id: int, quem: str, motivo: str,
             agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """Desfaz a importação (chamar em transação). Registro que outra importação ATIVA também trouxe fica (passa a ser
    dela); saldo que esta importação atualizou volta ao valor anterior, se a importação de antes segue ativa; o resto
    que veio dela sai. O registro da importação fica, marcado como desfeito.
    Devolve {'removidos', 'mantidos', 'restaurados'}."""
    motivo = (motivo or "").strip()
    if len(motivo) < 5:
        raise ErroAnalise("Informe o motivo (mínimo de 5 caracteres).")
    imp = con.execute("SELECT * FROM analise_importacoes WHERE id = ?", (imp_id,)).fetchone()
    if imp is None:
        raise ErroAnalise("Importação não encontrada.")
    if imp["desfeita_em"]:
        raise ErroAnalise("Esta importação já foi desfeita.")
    ativa = lambda i: i is not None and con.execute(  # noqa: E731
        "SELECT 1 FROM analise_importacoes WHERE id = ? AND desfeita_em IS NULL", (i,)).fetchone() is not None
    n = {"removidos": 0, "mantidos": 0, "restaurados": 0}
    contas_mudaram = False
    itens = con.execute("SELECT tabela, chave, anterior FROM analise_importacao_itens WHERE importacao_id = ?",
                        (imp_id,)).fetchall()
    for it in itens:
        t, chave = it["tabela"], it["chave"]
        outra = con.execute(
            "SELECT MAX(i.importacao_id) FROM analise_importacao_itens i JOIN analise_importacoes m "
            "ON m.id = i.importacao_id WHERE i.tabela = ? AND i.chave = ? AND i.importacao_id <> ? "
            "AND m.desfeita_em IS NULL", (t, chave, imp_id)).fetchone()[0]
        if t in ("L", "X"):
            tab = "analise_lancamentos" if t == "L" else "analise_extrato"
            if outra:
                con.execute(f"UPDATE {tab} SET importacao_id = ? WHERE chave = ? AND importacao_id = ?",
                            (outra, chave, imp_id))
                n["mantidos"] += 1
            else:
                n["removidos"] += con.execute(f"DELETE FROM {tab} WHERE chave = ?", (chave,)).rowcount
        elif t == "C":
            empresa, cod = chave.rsplit("|", 1)
            if outra:
                con.execute("UPDATE analise_contas SET importacao_id = ? WHERE empresa = ? AND codigo = ? "
                            "AND importacao_id = ?", (outra, empresa, int(cod), imp_id))
                n["mantidos"] += 1
            else:
                apagou = con.execute("DELETE FROM analise_contas WHERE empresa = ? AND codigo = ? AND natureza_manual "
                                     "IS NULL", (empresa, int(cod))).rowcount
                con.execute("UPDATE analise_contas SET importacao_id = NULL WHERE empresa = ? AND codigo = ?",
                            (empresa, int(cod)))
                n["removidos"] += apagou
                contas_mudaram = contas_mudaram or bool(apagou)
        else:  # saldo
            empresa, ini, fim, cod = chave.split("|")
            onde = (empresa, ini, fim, int(cod))
            r = con.execute("SELECT importacao_id FROM analise_saldos WHERE empresa = ? AND periodo_ini = ? AND "
                            "periodo_fim = ? AND codigo = ?", onde).fetchone()
            if r is None or r["importacao_id"] != imp_id:
                continue                               # valores de outra importação (mais nova): ficam
            ant = json.loads(it["anterior"]) if it["anterior"] else None
            if ant and ativa(ant["importacao_id"]):
                con.execute("UPDATE analise_saldos SET anterior = ?, debito = ?, credito = ?, atual = ?, "
                            "importacao_id = ? WHERE empresa = ? AND periodo_ini = ? AND periodo_fim = ? AND codigo = ?",
                            (ant["anterior"], ant["debito"], ant["credito"], ant["atual"], ant["importacao_id"],
                             *onde))
                n["restaurados"] += 1
            elif outra:
                con.execute("UPDATE analise_saldos SET importacao_id = ? WHERE empresa = ? AND periodo_ini = ? AND "
                            "periodo_fim = ? AND codigo = ?", (outra, *onde))
                n["mantidos"] += 1
            else:
                n["removidos"] += con.execute("DELETE FROM analise_saldos WHERE empresa = ? AND periodo_ini = ? AND "
                                              "periodo_fim = ? AND codigo = ?", onde).rowcount
    if contas_mudaram:
        recalcular_naturezas(con, imp["empresa"])
    con.execute("UPDATE analise_importacoes SET desfeita_em = ?, desfeita_por = ?, motivo_desfazer = ? WHERE id = ?",
                (_agora(agora), quem, motivo[:300], imp_id))
    return n


def importacoes(con: sqlite3.Connection, limite: int = 50) -> List[Dict[str, Any]]:
    out = []
    for r in con.execute("SELECT i.*, e.nome AS empresa_nome, b.apelido AS conta_nome FROM analise_importacoes i "
                         "JOIN empresas e ON e.cnpj = i.empresa LEFT JOIN analise_contas_bancarias b "
                         "ON b.id = i.conta_bancaria_id ORDER BY i.id DESC LIMIT ?", (limite,)):
        d = dict(r)
        d["tipo_rotulo"] = TIPOS.get(r["tipo"], r["tipo"])
        d["avisos"] = json.loads(r["avisos"]) if r["avisos"] else []
        out.append(d)
    return out


def mapa_salvo(con: sqlite3.Connection, assinatura: str) -> Optional[Dict[str, Any]]:
    if not assinatura:
        return None
    r = con.execute("SELECT mapa FROM analise_mapeamentos WHERE assinatura = ?", (assinatura,)).fetchone()
    return json.loads(r["mapa"]) if r else None


def salvar_mapa(con: sqlite3.Connection, assinatura: str, mapa: Dict[str, Any], quem: str,
                agora: Optional[dt.datetime] = None) -> None:
    if assinatura:
        con.execute("INSERT INTO analise_mapeamentos (assinatura, mapa, atualizado_em, por) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(assinatura) DO UPDATE SET mapa = excluded.mapa, atualizado_em = excluded.atualizado_em, "
                    "por = excluded.por", (assinatura, json.dumps(mapa), _agora(agora), quem))


# ================================================================================================ consultas
def empresas_com_dados(con: sqlite3.Connection) -> List[sqlite3.Row]:
    return con.execute(
        "SELECT e.cnpj, e.nome, e.apelido FROM empresas e WHERE e.cnpj IN (SELECT empresa FROM analise_importacoes "
        "WHERE desfeita_em IS NULL) ORDER BY COALESCE(NULLIF(e.apelido, ''), e.nome) COLLATE NOCASE").fetchall()


def competencias(con: sqlite3.Connection) -> List[str]:
    return [r[0] for r in con.execute(
        "SELECT competencia FROM analise_lancamentos UNION SELECT competencia FROM analise_extrato "
        "UNION SELECT substr(periodo_fim, 1, 7) FROM analise_saldos UNION SELECT substr(periodo_ini, 1, 7) FROM analise_saldos "
        "ORDER BY 1")]


def _meses(ini: str, fim: str) -> List[str]:
    out = []
    a, m = int(ini[:4]), int(ini[5:7])
    while f"{a:04d}-{m:02d}" <= fim and len(out) < 600:
        out.append(f"{a:04d}-{m:02d}")
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    return out


def _fim_mes(comp: str) -> str:
    a, m = int(comp[:4]), int(comp[5:7])
    prox = dt.date(a + (m == 12), 1 if m == 12 else m + 1, 1)
    return (prox - dt.timedelta(days=1)).isoformat()


def normalizar_filtros(con: sqlite3.Connection, args: Dict[str, Any]) -> Dict[str, Any]:
    """empresas (lista de CNPJ), de/ate (AAAA-MM), fontes (lista), conta (código; só com 1 empresa)."""
    validas = {r["cnpj"] for r in empresas_com_dados(con)}
    empresas = [e for e in (args.get("empresas") or []) if e in validas] or sorted(validas)
    comps = competencias(con)
    mes_ok = lambda v: bool(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", str(v or "")))  # noqa: E731
    de = args.get("de") if mes_ok(args.get("de")) else (comps[0] if comps else "")
    ate = args.get("ate") if mes_ok(args.get("ate")) else (comps[-1] if comps else "")
    if de and ate and de > ate:
        de, ate = ate, de
    fontes = [f for f in (args.get("fontes") or []) if f in FONTES] or list(FONTES)
    conta = None
    if len(empresas) == 1 and str(args.get("conta") or "").isdigit():
        conta = int(args["conta"])
    return {"empresas": empresas, "de": de, "ate": ate, "fontes": fontes, "conta": conta}


def _in(lista: List[str]) -> str:
    return ",".join("?" * len(lista)) or "NULL"


def dados(con: sqlite3.Connection, f: Dict[str, Any]) -> Dict[str, Any]:
    """Tudo o que o dashboard mostra, já agregado (centavos)."""
    empresas, de, ate = f["empresas"], f["de"], f["ate"]
    meses = _meses(de, ate) if de and ate else []
    nomes = {r["cnpj"]: (r["apelido"] or r["nome"]) for r in con.execute(
        f"SELECT cnpj, nome, apelido FROM empresas WHERE cnpj IN ({_in(empresas)})", empresas)}
    contas = {e: contas_empresa(con, e) for e in empresas}
    disp = {e: _disponivel(contas[e]) for e in empresas}
    por_classif = {e: {c["classificacao"]: c["descricao"] for c in contas[e].values()} for e in empresas}
    categorias_serie = {"RECEITA": "receitas", "CUSTO": "custos", "DESPESA": "despesas"}
    vazio = dict.fromkeys(categorias_serie.values(), 0)
    serie = {m: dict(vazio) for m in meses}
    fontes_mes = defaultdict(set)
    fontes_empresa = defaultdict(set)
    meses_com_lanc = set()
    disp_mes = {m: {"entradas": 0, "saidas": 0} for m in meses}
    mov_conta: Dict[Tuple[str, int], Dict[str, int]] = defaultdict(lambda: {"debito": 0, "credito": 0})
    grupos: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
    fontes_lanc = [x for x in f["fontes"] if x in FONTES_LANC]
    n_lanc = 0
    empresas_com_lanc = set()
    alertas: List[Dict[str, Any]] = []

    def natureza(e, cod):
        c = contas[e].get(cod)
        return c["natureza"] if c else "NAO_CLASSIFICADA"

    def grupo(e, cod, nivel=4):   # 4º nível (ex.: 3.2.1.01 Despesas com pessoal); conta rasa = ela mesma
        c = contas[e].get(cod)
        if not c:
            return f"Conta {cod} (sem plano)"
        partes = c["classificacao"].split(".")
        anc = ".".join(partes[:min(nivel, len(partes))])
        return (por_classif[e].get(anc) or c["descricao"]).strip().upper()

    cache_grupo: Dict[Tuple[str, int], str] = {}

    if empresas and meses and fontes_lanc:
        # Padrão do ERP confirmado nos lançamentos locais, inclusive nas partidas sem contrapartida.
        historico = "UPPER(LTRIM(COALESCE(historico, '')))"
        encerramento = f"{historico} LIKE 'ZERAMENTO DA CONTA%'"
        sql = (f"SELECT empresa, competencia, debito, credito, SUM(valor) AS v, COUNT(*) AS n, "
               f"{encerramento} AS encerramento FROM analise_lancamentos "
               f"WHERE empresa IN ({_in(empresas)}) AND competencia BETWEEN ? AND ? AND fonte IN ({_in(fontes_lanc)})")
        args: list = [*empresas, de, ate, *fontes_lanc]
        if f.get("conta"):
            sql += " AND (debito = ? OR credito = ?)"
            args += [f["conta"], f["conta"]]
        for r in con.execute(sql + " GROUP BY empresa, competencia, debito, credito, encerramento, valor < 0", args):
            e, m, d, c, v = r["empresa"], r["competencia"], r["debito"], r["credito"], r["v"]
            n_lanc += r["n"]
            empresas_com_lanc.add(e)
            meses_com_lanc.add((e, m))
            for cod, sinal in ((d, 1), (c, -1)):
                if not cod:
                    continue
                mov_conta[(e, cod)]["debito" if sinal > 0 else "credito"] += v
                nat = natureza(e, cod)
                if not r["encerramento"] and nat in categorias_serie:
                    chave_serie = categorias_serie[nat]
                    serie[m][chave_serie] += -sinal * v if nat == "RECEITA" else sinal * v
                    if (e, cod) not in cache_grupo:
                        cache_grupo[(e, cod)] = grupo(e, cod)
                    grupos[nat][cache_grupo[(e, cod)]] += -sinal * v if nat == "RECEITA" else sinal * v
            d_disp, c_disp = d in disp[e], c in disp[e]
            if d_disp != c_disp:
                movimento = v if d_disp else -v
                lado = "entradas" if movimento > 0 else "saidas"
                disp_mes[m][lado] += abs(movimento)

        for r in con.execute(
            f"SELECT empresa, periodo_ini, periodo_fim FROM analise_importacoes WHERE empresa IN ({_in(empresas)}) "
            f"AND tipo IN ({_in(fontes_lanc)}) AND desfeita_em IS NULL AND periodo_ini <= ? AND periodo_fim >= ?",
            [*empresas, *fontes_lanc, _fim_mes(ate), de + "-01"],
        ):
            for m in meses:
                if r["periodo_ini"] <= m + "-01" and r["periodo_fim"] >= _fim_mes(m):
                    meses_com_lanc.add((r["empresa"], m))

    for e, m in meses_com_lanc:
        fontes_mes[m].add("Razão/Lançamentos")
        fontes_empresa[e].add("Razão/Lançamentos")

    totais_bal = dict(vazio)
    if "BALANCETE" in f["fontes"] and meses:
        for e in empresas:
            saldos = con.execute(
                "SELECT periodo_ini, periodo_fim, codigo, debito, credito FROM analise_saldos "
                "WHERE empresa = ? AND periodo_ini >= ? AND periodo_fim <= ? "
                "ORDER BY julianday(periodo_fim) - julianday(periodo_ini) DESC, periodo_ini DESC",
                (e, de + "-01", _fim_mes(ate)),
            )
            periodos = defaultdict(list)
            for s in saldos:
                periodos[(s["periodo_ini"], s["periodo_fim"])].append(s)
            mensais = {
                ini[:7]: linhas for (ini, fim), linhas in periodos.items()
                if ini.endswith("-01") and fim == _fim_mes(ini[:7]) and (e, ini[:7]) not in meses_com_lanc
            }
            acumulado = next(
                ((ini, fim, linhas) for (ini, fim), linhas in periodos.items()
                 if ini[:7] != fim[:7] and not fontes_empresa[e] and
                 all(ini[:7] <= m <= fim[:7] for m in mensais)),
                None,
            )
            selecoes = [(m, linhas) for m, linhas in mensais.items()]
            if acumulado:
                ini, fim, linhas = acumulado
                selecoes.append((None, linhas))
                fontes_empresa[e].add(f"Balancete acumulado ({ini} a {fim})")
            for m, linhas in selecoes:
                if m:
                    fontes_mes[m].add("Balancete mensal")
                    if not acumulado:
                        fontes_empresa[e].add("Balancete mensal")
                for s in linhas:
                    c = contas[e].get(s["codigo"])
                    if not c or not c["analitica"] or (f.get("conta") and s["codigo"] != f["conta"]):
                        continue
                    nat = c["natureza"]
                    if nat not in categorias_serie:
                        continue
                    chave_serie = categorias_serie[nat]
                    mov = s["credito"] - s["debito"] if nat == "RECEITA" else s["debito"] - s["credito"]
                    if m:
                        serie[m][chave_serie] += mov
                    if not m or not acumulado:
                        grupos[nat][grupo(e, s["codigo"])] += mov
                    elif acumulado:
                        # O KPI usa o acumulado completo. Retira os meses também mostrados na série.
                        totais_bal[chave_serie] -= mov
                    if not m:
                        totais_bal[chave_serie] += mov

    fonte_resultado = {e: " + ".join(sorted(fontes)) for e, fontes in fontes_empresa.items() if fontes}
    receitas = sum(s["receitas"] for s in serie.values()) + totais_bal["receitas"]
    custos = sum(s["custos"] for s in serie.values()) + totais_bal["custos"]
    despesas_ = sum(s["despesas"] for s in serie.values()) + totais_bal["despesas"]
    resultado = receitas - custos - despesas_

    # ---------------------------------------------------------------- extrato
    fontes_ext = [x for x in f["fontes"] if x in FONTES_EXTRATO]
    ext_mes = {m: {"entradas": 0, "saidas": 0} for m in meses}
    ext_conta_mes: Dict[Tuple[int, str], int] = defaultdict(int)
    n_ext = 0
    if empresas and meses and fontes_ext:
        for r in con.execute(
                f"SELECT conta_bancaria_id AS cb, competencia, SUM(CASE WHEN valor > 0 THEN valor ELSE 0 END) AS ent, "
                f"SUM(CASE WHEN valor < 0 THEN -valor ELSE 0 END) AS sai, COUNT(*) AS n FROM analise_extrato "
                f"WHERE empresa IN ({_in(empresas)}) AND competencia BETWEEN ? AND ? AND fonte IN ({_in(fontes_ext)}) "
                f"GROUP BY conta_bancaria_id, competencia", [*empresas, de, ate, *fontes_ext]):
            ext_mes[r["competencia"]]["entradas"] += r["ent"]
            ext_mes[r["competencia"]]["saidas"] += r["sai"]
            ext_conta_mes[(r["cb"], r["competencia"])] = r["ent"] - r["sai"]
            n_ext += r["n"]

    # ---------------------------------------------------------------- saldo do Disponível no fim do período
    saldo_disp, base_saldo = None, []
    if meses and "BALANCETE" in f["fontes"]:
        for e in empresas:
            b = con.execute("SELECT MAX(periodo_fim) AS fim FROM analise_saldos WHERE empresa = ? AND periodo_fim <= ?",
                            (e, _fim_mes(ate))).fetchone()
            if not b or not b["fim"] or not disp[e]:
                continue
            ini_b = con.execute("SELECT MAX(periodo_ini) FROM analise_saldos WHERE empresa = ? AND periodo_fim = ?",
                                (e, b["fim"])).fetchone()[0]
            cods = sorted(disp[e])
            v = con.execute(f"SELECT COALESCE(SUM(atual), 0) FROM analise_saldos WHERE empresa = ? AND periodo_ini = ? "
                            f"AND periodo_fim = ? AND codigo IN ({_in(cods)})", (e, ini_b, b["fim"], *cods)).fetchone()[0]
            extra = 0
            if b["fim"] < _fim_mes(ate):
                q = con.execute(
                    f"SELECT COALESCE(SUM(CASE WHEN debito IN ({_in(cods)}) THEN valor ELSE 0 END), 0) - "
                    f"COALESCE(SUM(CASE WHEN credito IN ({_in(cods)}) THEN valor ELSE 0 END), 0) FROM analise_lancamentos "
                    f"WHERE empresa = ? AND data > ? AND data <= ?", (*cods, *cods, e, b["fim"], _fim_mes(ate))).fetchone()
                extra = q[0] or 0
            saldo_disp = (saldo_disp or 0) + v + extra
            base_saldo.append(f"{nomes.get(e, e)}: Balancete até {b['fim'][8:]}/{b['fim'][5:7]}/{b['fim'][:4]}"
                              + (" + Razão" if extra else ""))

    # ---------------------------------------------------------------- alertas
    alertas += _alertas_balancete(con, empresas, de, ate, contas, nomes)
    alertas += _alertas_extrato(con, empresas, meses, ext_conta_mes, nomes)
    alertas += _alertas_lacunas(con, empresas, meses, nomes)
    for e in empresas:
        if not contas[e] and e in empresas_com_lanc:
            alertas.append({"tipo": "PLANO", "titulo": "Plano de contas não importado", "empresa": nomes.get(e, e),
                            "detalhe": "Sem o Balancete, as contas não têm natureza: receitas, custos e despesas ficam "
                                       "zerados. Envie o Balancete desta empresa.", "itens": []})

    nao_class = sum(1 for e in empresas for (ee, cod) in mov_conta if ee == e and natureza(e, cod) == "NAO_CLASSIFICADA")
    top = sorted(mov_conta.items(), key=lambda kv: kv[1]["debito"] + kv[1]["credito"], reverse=True)[:10]
    top_contas = [{"empresa": nomes.get(e, e), "codigo": cod,
                   "descricao": contas[e].get(cod, {}).get("descricao", f"Conta {cod}") or f"Conta {cod}",
                   "natureza": NATUREZAS[natureza(e, cod)], "debito": v["debito"], "credito": v["credito"]}
                  for (e, cod), v in top]
    composicao = {nat: _top(grupos.get(nat, {}), 8) for nat in ("RECEITA", "CUSTO", "DESPESA")}
    return {
        "filtros": f, "meses": meses, "empresas": nomes,
        "kpis": {"receitas": receitas, "custos": custos, "despesas": despesas_, "custos_despesas": custos + despesas_,
                 "resultado": resultado, "margem": round(resultado * 100 / receitas, 1) if receitas else None,
                 "saldo_disponivel": saldo_disp, "saldo_base": base_saldo,
                 "entradas": sum(x["entradas"] for x in ext_mes.values()),
                 "saidas": sum(x["saidas"] for x in ext_mes.values()),
                 "lancamentos": n_lanc, "transacoes": n_ext, "alertas": len(alertas), "nao_classificadas": nao_class,
                 "fonte_resultado": fonte_resultado},
        "serie": [{"mes": m, **serie[m], "resultado": serie[m]["receitas"] - serie[m]["custos"] - serie[m]["despesas"],
                   "fonte": " + ".join(sorted(fontes_mes[m])) or None}
                  for m in meses],
        "caixa": [{"mes": m, "extrato_entradas": ext_mes[m]["entradas"], "extrato_saidas": ext_mes[m]["saidas"],
                   "razao_entradas": disp_mes[m]["entradas"], "razao_saidas": disp_mes[m]["saidas"]} for m in meses],
        "composicao": composicao,
        "composicao_natureza": {NATUREZAS[k]: sum(v for _, v in composicao[k]["itens"]) + composicao[k]["outros"]
                                for k in composicao},
        "top_contas": top_contas,
        "alertas": alertas,
    }


def _top(d: Dict[str, int], n: int) -> Dict[str, Any]:
    itens = sorted(((k, v) for k, v in d.items() if v), key=lambda kv: abs(kv[1]), reverse=True)
    return {"itens": itens[:n], "outros": sum(v for _, v in itens[n:])}


def _br(c: int) -> str:
    s = f"{abs(c) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if c < 0 else "") + "R$ " + s


def _data_br(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"


def _cobre(con, empresa: str, ini: str, fim: str) -> bool:
    """As importações de Razão/Lançamentos (não desfeitas) cobrem o período [ini, fim]?"""
    faixas = sorted((r["periodo_ini"], r["periodo_fim"]) for r in con.execute(
        "SELECT periodo_ini, periodo_fim FROM analise_importacoes WHERE empresa = ? AND tipo IN ('RAZAO', 'LANCAMENTOS') "
        "AND desfeita_em IS NULL AND periodo_ini IS NOT NULL", (empresa,)))
    atual = ini
    for a, b in faixas:
        if a > atual:
            break
        if b >= atual:
            atual = (dt.date.fromisoformat(b) + dt.timedelta(days=1)).isoformat()
            if atual > fim:
                return True
    return atual > fim


def _alertas_balancete(con, empresas, de, ate, contas, nomes) -> List[Dict[str, Any]]:
    out = []
    if not de:
        return out
    for e in empresas:
        for b in con.execute("SELECT periodo_ini, periodo_fim FROM analise_saldos WHERE empresa = ? AND periodo_fim >= ? "
                             "AND periodo_ini <= ? GROUP BY periodo_ini, periodo_fim", (e, de + "-01", _fim_mes(ate))).fetchall():
            ini, fim = b["periodo_ini"], b["periodo_fim"]
            per = f"{_data_br(ini)} a {_data_br(fim)}"
            saldos = con.execute("SELECT * FROM analise_saldos WHERE empresa = ? AND periodo_ini = ? AND periodo_fim = ?",
                                 (e, ini, fim)).fetchall()
            # (b) Balancete que não fecha
            nao_fecha = [s for s in saldos if abs(s["anterior"] + s["debito"] - s["credito"] - s["atual"]) > TOLERANCIA]
            analiticas = [s for s in saldos if contas[e].get(s["codigo"], {}).get("analitica", True)]
            sd, sc = sum(s["debito"] for s in analiticas), sum(s["credito"] for s in analiticas)
            if nao_fecha or abs(sd - sc) > TOLERANCIA:
                itens = [{"conta": _rotulo(contas[e], s["codigo"]), "a": s["anterior"] + s["debito"] - s["credito"],
                          "b": s["atual"]} for s in nao_fecha[:LIMITE_DETALHES]]
                if abs(sd - sc) > TOLERANCIA:
                    itens.insert(0, {"conta": "Total de débitos x créditos (analíticas)", "a": sd, "b": sc})
                out.append({"tipo": "BALANCETE", "empresa": nomes.get(e, e), "titulo": f"Balancete {per} não fecha",
                            "detalhe": f"{len(nao_fecha)} conta(s) com Saldo anterior + Débito − Crédito diferente do "
                                       "Saldo atual." if nao_fecha else "A soma dos débitos difere da soma dos créditos.",
                            "rotulo_a": "Calculado", "rotulo_b": "Informado", "itens": itens})
            # (a) Balancete x Razão
            if not _cobre(con, e, ini, fim):
                continue
            razao: Dict[int, List[int]] = defaultdict(lambda: [0, 0])
            for r in con.execute("SELECT debito, credito, SUM(valor) AS v FROM analise_lancamentos WHERE empresa = ? "
                                 "AND data BETWEEN ? AND ? GROUP BY debito, credito", (e, ini, fim)):
                if r["debito"]:
                    razao[r["debito"]][0] += r["v"]
                if r["credito"]:
                    razao[r["credito"]][1] += r["v"]
            div = []
            vistos = set()
            for s in analiticas:
                vistos.add(s["codigo"])
                rd, rc = razao.get(s["codigo"], [0, 0])
                if abs(rd - s["debito"]) > TOLERANCIA or abs(rc - s["credito"]) > TOLERANCIA:
                    div.append((s["codigo"], s["debito"] - s["credito"], rd - rc))
            for cod, (rd, rc) in razao.items():
                if cod not in vistos and contas[e].get(cod, {}).get("analitica", True) and abs(rd - rc) > TOLERANCIA \
                        and not any(x["codigo"] == cod for x in saldos):
                    div.append((cod, 0, rd - rc))
            if div:
                div.sort(key=lambda x: abs(x[1] - x[2]), reverse=True)
                out.append({"tipo": "RAZAO_BALANCETE", "empresa": nomes.get(e, e),
                            "titulo": f"Balancete x Razão ({per}): {len(div)} conta(s) divergente(s)",
                            "detalhe": "Movimento do período (débitos − créditos) por conta analítica. Nenhuma fonte "
                                       "prevalece: confira no ERP.", "rotulo_a": "Balancete", "rotulo_b": "Razão",
                            "itens": [{"conta": _rotulo(contas[e], c), "a": a, "b": b}
                                      for c, a, b in div[:LIMITE_DETALHES]]})
    return out


def _rotulo(contas: Dict[int, Dict[str, Any]], cod: int) -> str:
    c = contas.get(cod)
    return f"{cod} - {c['descricao']}" if c else f"{cod} - (fora do plano importado)"


def _alertas_extrato(con, empresas, meses, ext_conta_mes, nomes) -> List[Dict[str, Any]]:
    out = []
    if not meses:
        return out
    for b in contas_bancarias(con, empresas):
        if not b["conta_contabil"]:
            continue
        itens = []
        for m in meses:
            if (b["id"], m) not in ext_conta_mes:
                continue
            r = con.execute("SELECT COUNT(*) AS n, COALESCE(SUM(CASE WHEN debito = ? THEN valor ELSE 0 END), 0) - "
                            "COALESCE(SUM(CASE WHEN credito = ? THEN valor ELSE 0 END), 0) AS mov FROM analise_lancamentos "
                            "WHERE empresa = ? AND competencia = ?",
                            (b["conta_contabil"], b["conta_contabil"], b["empresa"], m)).fetchone()
            if not r["n"]:
                continue
            if abs(ext_conta_mes[(b["id"], m)] - r["mov"]) > TOLERANCIA:
                itens.append({"conta": f"{m[5:]}/{m[:4]}", "a": ext_conta_mes[(b["id"], m)], "b": r["mov"]})
        if itens:
            out.append({"tipo": "EXTRATO_RAZAO", "empresa": nomes.get(b["empresa"], b["empresa"]),
                        "titulo": f"Extrato x Razão: {b['apelido']} (conta {b['conta_contabil']})",
                        "detalhe": f"{len(itens)} mês(es) com movimento líquido diferente.", "rotulo_a": "Extrato",
                        "rotulo_b": "Razão", "itens": itens[:LIMITE_DETALHES]})
    return out


def _alertas_lacunas(con, empresas, meses, nomes) -> List[Dict[str, Any]]:
    out = []
    if not meses:
        return out
    for e in empresas:
        comps = [r[0] for r in con.execute("SELECT DISTINCT competencia FROM analise_lancamentos WHERE empresa = ? AND "
                                           "competencia BETWEEN ? AND ? ORDER BY 1", (e, meses[0], meses[-1]))]
        if len(comps) >= 2:
            faltam = [m for m in _meses(comps[0], comps[-1]) if m not in set(comps)]
            if faltam:
                out.append({"tipo": "LACUNA", "empresa": nomes.get(e, e),
                            "titulo": f"Meses sem lançamentos: {', '.join(m[5:] + '/' + m[:4] for m in faltam[:12])}",
                            "detalhe": "Há lançamentos antes e depois destes meses. Falta importar o Razão ou o mês não "
                                       "foi contabilizado.", "itens": []})
    for b in contas_bancarias(con, empresas):
        comps = [r[0] for r in con.execute("SELECT DISTINCT competencia FROM analise_extrato WHERE conta_bancaria_id = ? "
                                           "AND competencia BETWEEN ? AND ? ORDER BY 1", (b["id"], meses[0], meses[-1]))]
        if len(comps) >= 2:
            faltam = [m for m in _meses(comps[0], comps[-1]) if m not in set(comps)]
            if faltam:
                out.append({"tipo": "LACUNA", "empresa": nomes.get(b["empresa"], b["empresa"]),
                            "titulo": f"Extrato {b['apelido']} sem movimento em: "
                                      f"{', '.join(m[5:] + '/' + m[:4] for m in faltam[:12])}",
                            "detalhe": "Falta importar o extrato desses meses (ou a conta não teve movimento).",
                            "itens": []})
    return out


def movimentos(con: sqlite3.Connection, f: Dict[str, Any], tipo: str, pagina: int = 1, por_pagina: int = 50,
               busca: str = "") -> Dict[str, Any]:
    """Tabela paginada: tipo 'lancamentos' ou 'extrato'."""
    empresas, de, ate = f["empresas"], f["de"], f["ate"]
    pagina = max(1, pagina)
    if not empresas or not de:
        return {"linhas": [], "total": 0, "pagina": 1, "paginas": 1}
    if tipo == "extrato":
        fontes = [x for x in f["fontes"] if x in FONTES_EXTRATO]
        sql = (f"FROM analise_extrato x JOIN analise_contas_bancarias b ON b.id = x.conta_bancaria_id "
               f"JOIN empresas e ON e.cnpj = x.empresa WHERE x.empresa IN ({_in(empresas)}) AND x.competencia "
               f"BETWEEN ? AND ? AND x.fonte IN ({_in(fontes)})")
        args: list = [*empresas, de, ate, *fontes]
        if busca:
            sql += " AND (x.descricao LIKE ? OR x.documento LIKE ?)"
            args += [f"%{busca}%"] * 2
        total = con.execute("SELECT COUNT(*) " + sql, args).fetchone()[0]
        linhas = [dict(r) for r in con.execute(
            "SELECT x.data, COALESCE(NULLIF(e.apelido, ''), e.nome) AS empresa, b.apelido AS conta, x.descricao, "
            "x.documento, x.valor, x.fonte " + sql + " ORDER BY x.data DESC, x.id DESC LIMIT ? OFFSET ?",
            args + [por_pagina, (pagina - 1) * por_pagina])]
    else:
        fontes = [x for x in f["fontes"] if x in FONTES_LANC]
        sql = (f"FROM analise_lancamentos l JOIN empresas e ON e.cnpj = l.empresa WHERE l.empresa IN ({_in(empresas)}) "
               f"AND l.competencia BETWEEN ? AND ? AND l.fonte IN ({_in(fontes)})")
        args = [*empresas, de, ate, *fontes]
        if f.get("conta"):
            sql += " AND (l.debito = ? OR l.credito = ?)"
            args += [f["conta"]] * 2
        if busca:
            sql += " AND (l.historico LIKE ? OR l.numero = ?)"
            args += [f"%{busca}%", busca]
        total = con.execute("SELECT COUNT(*) " + sql, args).fetchone()[0]
        linhas = [dict(r) for r in con.execute(
            "SELECT l.data, COALESCE(NULLIF(e.apelido, ''), e.nome) AS empresa, l.numero, l.debito, l.credito, l.valor, "
            "l.historico, l.fonte " + sql + " ORDER BY l.data DESC, l.id DESC LIMIT ? OFFSET ?",
            args + [por_pagina, (pagina - 1) * por_pagina])]
    for l in linhas:
        l["fonte"] = FONTES.get(l["fonte"], l["fonte"])
    return {"linhas": linhas, "total": total, "pagina": pagina, "paginas": max(1, -(-total // por_pagina))}


def contas_para_filtro(con: sqlite3.Connection, empresa: str) -> List[Dict[str, Any]]:
    return [{"codigo": r["codigo"], "rotulo": f"{r['classificacao']} {r['descricao']} ({r['codigo']})",
             "natureza": r["natureza_manual"] or r["natureza"], "manual": bool(r["natureza_manual"])}
            for r in con.execute("SELECT * FROM analise_contas WHERE empresa = ? AND analitica = 1 "
                                 "ORDER BY classificacao", (empresa,))]
