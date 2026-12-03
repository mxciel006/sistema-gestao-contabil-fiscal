"""Conciliação de Despesas no banco (24/11/2026, autorizado pelo usuário).

- Lançamentos contábeis (relatório Lançamentos ou Razão convertido) e linhas da Despesas gerada ficam no banco com
  CHAVE ÚNICA: reenviar a mesma competência não duplica e nunca apaga baixas bancárias já conciliadas
  (resumo "X novos, Y atualizados, Z mantidos").
- Movimento bancário (exportado do sistema financeiro da Empresa Demo): só os PAGAMENTOS entram na conciliação; recebimentos
  ficam registrados como IGNORADO; linhas repetidas idênticas são descartadas e contadas.
- Conciliação automática com tolerância configurável (padrão ±3 dias úteis e R$ 0,05); o que não casar vai para a
  fila de exceções e pode ser vinculado à mão. Vínculo manual nunca é desfeito pela conciliação automática.
- O pagamento só MARCA a despesa como paga (Valor pago / Data baixa / Banco); nenhum lançamento contábil é gerado.
- Regras De-Para de histórico (termo -> categoria + descrição padronizada) aplicadas na importação.
- Competência fechada bloqueia gerar, importar, vincular e reaplicar regras até ser reaberta (com motivo).
Funções que gravam NÃO abrem transação: quem chama (tela ou execução) controla BEGIN/COMMIT.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import re
import sqlite3
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from despesas_auto import util

from . import db


class ErroDespesas(ValueError):
    pass


# --------------------------------------------------------------------------------------------- utilidades
def dec(v) -> Decimal:
    if v in (None, ""):
        return Decimal(0)
    if isinstance(v, (int, float)):
        v = repr(float(v))
    try:
        return Decimal(str(v).replace("R$", "").strip()).quantize(Decimal("0.01"), ROUND_HALF_UP)
    except InvalidOperation:
        raise ErroDespesas(f"Valor inválido: {v}") from None


def txt2(v) -> str:
    return str(dec(v))


def data_iso(v) -> Optional[str]:
    d = util.to_date(v) if v not in (None, "") else None
    return d.isoformat() if d else None


def comp_de(data: str) -> str:
    return data[:7]


def comp_br(comp: str) -> str:
    return f"{comp[5:7]}/{comp[:4]}" if comp and len(comp) == 7 else (comp or "")


def _hash(*partes) -> str:
    return hashlib.sha1("|".join("" if p is None else str(p) for p in partes).encode("utf-8")).hexdigest()


def _norm(v) -> str:
    return util.norm_txt(v or "")


def so_numero(v) -> str:
    """Nº de documento comparável: dígitos antes de '/', sem zeros à esquerda ('044886/2' -> '44886')."""
    base = str(v or "").split("/")[0]
    return re.sub(r"\D", "", base).lstrip("0")


def parametros_conciliacao(con: sqlite3.Connection) -> Tuple[int, Decimal]:
    dias = int(db.ler_parametro(con, "conc_dias_uteis", "3") or 3)
    tol = dec(db.ler_parametro(con, "conc_tolerancia", "0.05") or "0.05")
    return dias, tol


def salvar_parametros_conciliacao(con: sqlite3.Connection, dias, tol) -> None:
    try:
        d = int(str(dias).strip())
        t = dec(str(tol).replace(",", "."))
    except (ValueError, ErroDespesas):
        raise ErroDespesas("Informe números válidos para dias úteis e tolerância.") from None
    if not 0 <= d <= 30 or not Decimal(0) <= t <= Decimal("100"):
        raise ErroDespesas("Use de 0 a 30 dias úteis e tolerância de R$ 0,00 a R$ 100,00.")
    db.gravar_parametro(con, "conc_dias_uteis", str(d))
    db.gravar_parametro(con, "conc_tolerancia", str(t))


def feriados(con: sqlite3.Connection) -> set:
    return {r["data"] for r in con.execute("SELECT data FROM feriados WHERE uf = ''")}   # nacionais


def dias_uteis_entre(a: dt.date, b: dt.date, fer: set) -> int:
    """Dias úteis entre duas datas (0 = mesmo dia útil); fim de semana e feriados cadastrados não contam."""
    if a > b:
        a, b = b, a
    n, d = 0, a
    while d < b:
        d += dt.timedelta(days=1)
        if d.weekday() < 5 and d.isoformat() not in fer:
            n += 1
    return n


# --------------------------------------------------------------------------------------------- trava de competência
def competencia_fechada(con: sqlite3.Connection, cnpj: str, comp: str) -> bool:
    r = con.execute("SELECT fechada FROM competencias_fechadas WHERE cnpj = ? AND competencia = ?", (cnpj, comp)).fetchone()
    return bool(r and r["fechada"])


def exigir_abertas(con: sqlite3.Connection, cnpj: str, comps: Iterable[str]) -> None:
    fechadas = sorted({c for c in comps if c and competencia_fechada(con, cnpj, c)})
    if fechadas:
        raise ErroDespesas("Competência fechada: " + ", ".join(comp_br(c) for c in fechadas)
                           + ". Reabra a competência (com motivo) para alterar.")


def fechar(con: sqlite3.Connection, cnpj: str, comp: str, quem: str, motivo: str = "",
           agora: Optional[dt.datetime] = None) -> None:
    _trocar(con, cnpj, comp, 1, quem, motivo, agora)


def reabrir(con: sqlite3.Connection, cnpj: str, comp: str, quem: str, motivo: str,
            agora: Optional[dt.datetime] = None) -> None:
    if len((motivo or "").strip()) < 5:
        raise ErroDespesas("Informe o motivo para reabrir a competência.")
    _trocar(con, cnpj, comp, 0, quem, motivo, agora)


def _trocar(con, cnpj, comp, fechada, quem, motivo, agora) -> None:
    if not re.fullmatch(r"\d{4}-\d{2}", comp or ""):
        raise ErroDespesas("Competência inválida.")
    agora_txt = db.agora_txt(agora)
    con.execute("INSERT INTO competencias_fechadas (cnpj, competencia, fechada, atualizado_em, atualizado_por, motivo) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(cnpj, competencia) DO UPDATE SET fechada = excluded.fechada, "
                "atualizado_em = excluded.atualizado_em, atualizado_por = excluded.atualizado_por, motivo = excluded.motivo",
                (cnpj, comp, fechada, agora_txt, quem, motivo))
    con.execute("INSERT INTO competencia_eventos (cnpj, competencia, acao, data_hora, usuario, motivo) "
                "VALUES (?, ?, ?, ?, ?, ?)", (cnpj, comp, "FECHOU" if fechada else "REABRIU", agora_txt, quem, motivo))


# --------------------------------------------------------------------------------------------- regras De-Para
def regras(con: sqlite3.Connection, so_ativas: bool = True) -> list:
    sql = "SELECT * FROM regras_historico" + (" WHERE ativa = 1" if so_ativas else "")
    return con.execute(sql + " ORDER BY LENGTH(termo) DESC, termo").fetchall()


def aplicador(con: sqlite3.Connection):
    """Devolve f(texto) -> (categoria, descrição padronizada); a regra de termo mais longo vence."""
    lista = [(_norm(r["termo"]), r["categoria"], r["descricao_padronizada"]) for r in regras(con)]

    def aplicar(texto: str) -> Tuple[Optional[str], Optional[str]]:
        t = f" {_norm(texto)} "
        for termo, cat, desc in lista:
            if termo and f" {termo} " in t:
                return cat, desc
        return None, None
    return aplicar


def salvar_regra(con: sqlite3.Connection, termo: str, categoria: str, descricao: str, quem: str,
                 agora: Optional[dt.datetime] = None) -> None:
    termo, categoria, descricao = (" ".join((x or "").split()) for x in (termo, categoria, descricao))
    if len(_norm(termo)) < 2 or not categoria or not descricao:
        raise ErroDespesas("Preencha termo, categoria e descrição padronizada.")
    con.execute("INSERT INTO regras_historico (termo, categoria, descricao_padronizada, ativa, criado_em, criado_por) "
                "VALUES (?, ?, ?, 1, ?, ?) ON CONFLICT(termo) DO UPDATE SET categoria = excluded.categoria, "
                "descricao_padronizada = excluded.descricao_padronizada, ativa = 1",
                (termo[:80], categoria[:60], descricao[:120], db.agora_txt(agora), quem))


def reaplicar_regras(con: sqlite3.Connection, cnpj: str, comp: str) -> int:
    exigir_abertas(con, cnpj, [comp])
    f = aplicador(con)
    n = 0
    for tabela in ("lancamentos_contabeis", "movimento_bancario"):
        for r in con.execute(f"SELECT id, historico FROM {tabela} WHERE cnpj = ? AND competencia = ?", (cnpj, comp)):
            cat, desc = f(r["historico"])
            con.execute(f"UPDATE {tabela} SET categoria = ?, historico_padrao = ? WHERE id = ?", (cat, desc, r["id"]))
            n += 1
    return n


# --------------------------------------------------------------------------------------------- lançamentos contábeis
def importar_lancamentos(con: sqlite3.Connection, cnpj: str, achados, agora: Optional[dt.datetime] = None) -> Dict:
    """`achados` = ArquivoIdentificado do tipo LANCAMENTOS (relatório ou Razão convertido). Chave = data + débito +
    crédito + valor + ocorrência (o relatório Lançamentos não traz o nº, o Razão traz: o nº é guardado quando vier)."""
    f = aplicador(con)
    agora_txt = db.agora_txt(agora)
    st = {"novos": 0, "atualizados": 0, "mantidos": 0, "bloqueados": 0}
    for a in achados:
        origem = "RAZAO" if (a.totais or {}).get("origem") == "RAZAO" else "LANCAMENTOS"
        ocorr: Dict[tuple, int] = {}
        for l in a.dados:
            data = l.data.isoformat()
            comp = comp_de(data)
            if competencia_fechada(con, cnpj, comp):
                st["bloqueados"] += 1
                continue
            base = (cnpj, data, l.debito or 0, l.credito or 0, txt2(l.valor))
            ocorr[base] = ocorr.get(base, 0) + 1
            chave = _hash(*base, ocorr[base])
            cat, desc = f(l.historico)
            atual = con.execute("SELECT id, historico, numero, categoria, historico_padrao FROM lancamentos_contabeis "
                                "WHERE chave = ?", (chave,)).fetchone()
            numero = getattr(l, "numero", "") or ""
            if atual is None:
                con.execute("INSERT INTO lancamentos_contabeis (cnpj, competencia, data, numero, debito, credito, valor, "
                            "historico, historico_padrao, categoria, origem, arquivo_origem, chave, criado_em) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (cnpj, comp, data, numero, l.debito or None, l.credito or None, txt2(l.valor), l.historico,
                             desc, cat, origem, a.caminho.name, chave, agora_txt))
                st["novos"] += 1
                continue
            novo_num = numero or atual["numero"]
            if (atual["historico"] or "") != (l.historico or "") or (atual["numero"] or "") != (novo_num or "") \
                    or atual["categoria"] != cat or atual["historico_padrao"] != desc:
                con.execute("UPDATE lancamentos_contabeis SET historico = ?, numero = ?, categoria = ?, "
                            "historico_padrao = ?, origem = ?, arquivo_origem = ?, atualizado_em = ? WHERE id = ?",
                            (l.historico, novo_num, cat, desc, origem, a.caminho.name, agora_txt, atual["id"]))
                st["atualizados"] += 1
            else:
                st["mantidos"] += 1
    return st


# --------------------------------------------------------------------------------------------- linhas da Despesas
def _ler_planilha(caminho: Path, aba: Optional[str] = None) -> List[Dict]:
    import openpyxl
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    ws = wb[aba] if aba else wb.worksheets[0]
    linhas = list(ws.iter_rows(values_only=True))
    wb.close()
    if not linhas:
        return []
    cab = [str(c).strip() if c is not None else "" for c in linhas[0]]
    out = []
    for r in linhas[1:]:
        if not any(v not in (None, "") for v in r):
            continue
        d: Dict = {}
        for i, nome in enumerate(cab):
            if nome and nome not in d:
                d[nome] = r[i] if i < len(r) else None
        out.append(d)
    return out


def chave_linha(cnpj: str, comp: str, numero, fornecedor, emissao, valor, ocorr: int) -> str:
    return _hash(cnpj, comp, so_numero(numero) or str(numero or ""), _norm(fornecedor), emissao or "", txt2(valor), ocorr)


def _lancamento_erp(con, cnpj, debito, credito, valor, emissao) -> Optional[str]:
    """Rastreabilidade: o lançamento contábil que corresponde à linha (mesmas contas e valor)."""
    if not debito or not credito:
        return None
    try:
        d, c = int(float(debito)), int(float(credito))
    except (TypeError, ValueError):
        return None
    r = con.execute("SELECT data, numero, origem FROM lancamentos_contabeis WHERE cnpj = ? AND debito = ? AND credito = ? "
                    "AND valor = ? ORDER BY ABS(julianday(data) - julianday(COALESCE(?, data))) LIMIT 1",
                    (cnpj, d, c, txt2(valor), emissao)).fetchone()
    if r is None:
        return None
    quando = f"{r['data'][8:10]}/{r['data'][5:7]}/{r['data'][:4]}"
    return f"nº {r['numero']} de {quando} ({r['origem'].title()})" if r["numero"] else f"lançamento de {quando} ({r['origem'].title()})"


def gravar_linhas_execucao(con: sqlite3.Connection, eid: int, cnpj: str, pasta_comp: Path, comp: str,
                           agora: Optional[dt.datetime] = None) -> Dict:
    """Lê Despesas_*.xlsx + Conferencia_*.xlsx (mesma ordem de linhas) e faz o upsert das linhas da competência."""
    st = {"novos": 0, "atualizados": 0, "mantidos": 0}
    conf_arq = next(iter(sorted(pasta_comp.glob("Conferencia_*.xlsx"))), None)
    desp_arq = next(iter(sorted(p for p in pasta_comp.glob("Despesas*.xlsx"))), None)
    if conf_arq is None:
        return st
    conf = _ler_planilha(conf_arq, "Linhas")
    desp = _ler_planilha(desp_arq) if desp_arq else []
    alinhado = len(desp) == len(conf)
    agora_txt = db.agora_txt(agora)
    ocorr: Dict[tuple, int] = {}
    for i, c in enumerate(conf):
        dsp = desp[i] if alinhado else {}
        numero = c.get("Número")
        fornecedor = c.get("Fornecedor")
        emissao = data_iso(c.get("Emissão"))
        valor = c.get("Valor parcela")
        if valor in (None, ""):
            continue
        base = (comp, so_numero(numero), _norm(fornecedor), emissao, txt2(valor))
        ocorr[base] = ocorr.get(base, 0) + 1
        chave = chave_linha(cnpj, comp, numero, fornecedor, emissao, valor, ocorr[base])
        campos = {
            "execucao_id": eid, "numero": str(numero or ""), "fornecedor": str(fornecedor or ""),
            "cnpj_fornecedor": str(c.get("CNPJ/CPF") or ""), "natureza": str(c.get("Natureza") or ""),
            "emissao": emissao, "vencimento": data_iso(dsp.get("Vencimento real") or dsp.get("Vencimento nominal")),
            "valor_parcela": txt2(valor), "debito": str(c.get("DÉBITO") or ""), "credito": str(c.get("CRÉDITO") or ""),
            "situacao": str(c.get("STATUS") or ""), "destino": str(c.get("DESTINO") or ""),
            "motivo": str(c.get("Motivo") or ""),
            "arquivo_origem": f"{c.get('Arquivo') or '?'} (linha {c.get('Linha') or '?'}) → {conf_arq.parent.name}/"
                              f"{(desp_arq or conf_arq).name}",
            "num_lancamento_erp": _lancamento_erp(con, cnpj, c.get("DÉBITO"), c.get("CRÉDITO"), valor, emissao),
        }
        atual = con.execute("SELECT * FROM despesas_linhas WHERE chave = ?", (chave,)).fetchone()
        if atual is None:
            pago = dsp.get("Valor pago")
            baixa = data_iso(dsp.get("Data baixa"))
            con.execute(f"INSERT INTO despesas_linhas (cnpj, competencia, chave, {', '.join(campos)}, data_baixa, "
                        f"valor_pago, referencia_baixa, vinculo, criado_em) VALUES (?, ?, ?, {', '.join('?' * len(campos))}, "
                        "?, ?, ?, ?, ?)",
                        (cnpj, comp, chave, *campos.values(), baixa, txt2(pago) if pago not in (None, "") and baixa else None,
                         f"planilha do ERP: {dsp.get('Banco') or ''} {dsp.get('Hist. Baixa') or ''}".strip()
                         if baixa else None, "PLANILHA" if baixa else None, agora_txt))
            st["novos"] += 1
            continue
        mudou = {k: v for k, v in campos.items() if k != "execucao_id" and (atual[k] or None) != (v or None)}
        if mudou or atual["execucao_id"] != eid:
            sets = ", ".join(f"{k} = ?" for k in campos)
            con.execute(f"UPDATE despesas_linhas SET {sets}, atualizado_em = ? WHERE id = ?",   # baixa preservada
                        (*campos.values(), agora_txt, atual["id"]))
        st["atualizados" if mudou else "mantidos"] += 1
    return st


# --------------------------------------------------------------------------------------------- movimento bancário
def ler_movimento(conteudo: bytes) -> Dict:
    """Movimento bancário exportado do sistema financeiro (Data, Título, Apelido, Banco, Histórico, O.S, Crédito,
    Débito, Saldo). Débito = pagamento (valor negativo), Crédito = recebimento."""
    from python_calamine import CalamineWorkbook
    try:
        wb = CalamineWorkbook.from_filelike(io.BytesIO(conteudo))
        linhas = wb.get_sheet_by_name(wb.sheet_names[0]).to_python()
    except Exception as exc:
        raise ErroDespesas(f"Não foi possível ler o arquivo: {exc}") from None
    h = next((i for i, r in enumerate(linhas[:20])
              if {"DATA", "BANCO", "SALDO"} <= {_norm(c) for c in r if isinstance(c, str)}), None)
    if h is None:
        raise ErroDespesas("Não é um movimento bancário (cabeçalho Data / Banco / Saldo não encontrado).")
    cab = [_norm(c) if isinstance(c, str) else "" for c in linhas[h]]
    corpo = linhas[h + 1:]

    def col(nome: str, numerica: bool = False) -> Optional[int]:
        idx = [i for i, c in enumerate(cab) if c == nome]
        if not idx:
            return None
        if not numerica or len(idx) == 1:
            return idx[-1] if numerica else idx[0]
        # 'DÉBITO'/'Débito' aparecem duas vezes: vale a coluna que tem valores
        return max(idx, key=lambda i: sum(1 for r in corpo if i < len(r) and isinstance(r[i], (int, float))))
    c = {"data": col("DATA"), "titulo": col("TITULO"), "apelido": col("APELIDO"), "banco": col("BANCO"),
         "hist": col("HISTORICO"), "os": col("O S"), "cred": col("CREDITO", True), "deb": col("DEBITO", True)}
    if c["data"] is None or (c["cred"] is None and c["deb"] is None):
        raise ErroDespesas("Colunas Data e Crédito/Débito não encontradas no movimento.")

    def v(r, k):
        i = c.get(k)
        return r[i] if i is not None and i < len(r) else None
    itens, vistos = [], set()
    st = {"lidas": 0, "duplicadas": 0, "recebimentos": 0, "pagamentos": 0, "sem_valor": 0, "sem_historico": 0,
          "sem_titulo": 0}
    for n, r in enumerate(corpo, start=h + 2):
        data = data_iso(v(r, "data"))
        if not data:
            continue
        st["lidas"] += 1
        deb, cred = util.to_float(v(r, "deb")), util.to_float(v(r, "cred"))
        if deb:
            tipo, valor = "PAGAMENTO", abs(deb)
        elif cred:
            tipo, valor = "RECEBIMENTO", abs(cred)
        else:
            st["sem_valor"] += 1
            continue
        titulo = str(v(r, "titulo") or "").strip()
        if isinstance(v(r, "titulo"), float) and v(r, "titulo").is_integer():
            titulo = str(int(v(r, "titulo")))
        item = {"data": data, "titulo": titulo, "fornecedor": str(v(r, "apelido") or "").strip(),
                "banco": str(v(r, "banco") or "").strip(), "historico": str(v(r, "hist") or "").strip(),
                "os": str(int(v(r, "os"))) if isinstance(v(r, "os"), float) else str(v(r, "os") or "").strip(),
                "valor": txt2(valor), "tipo": tipo, "linha": n}
        ident = (item["data"], item["titulo"], _norm(item["fornecedor"]), item["banco"], item["historico"],
                 item["valor"], tipo)
        if ident in vistos:
            st["duplicadas"] += 1
            continue
        vistos.add(ident)
        st["pagamentos" if tipo == "PAGAMENTO" else "recebimentos"] += 1
        st["sem_historico"] += not item["historico"]
        st["sem_titulo"] += not item["titulo"]
        itens.append(item)
    if not itens:
        raise ErroDespesas("O arquivo não tem movimentos com data e valor.")
    return {"itens": itens, "resumo": st}


def importar_movimento(con: sqlite3.Connection, cnpj: str, conteudo: bytes, arquivo: str, quem: str,
                       agora: Optional[dt.datetime] = None) -> Dict:
    lido = ler_movimento(conteudo)
    f = aplicador(con)
    agora_txt = db.agora_txt(agora)
    st = dict(lido["resumo"], novos=0, atualizados=0, mantidos=0, bloqueados=0)
    comps = set()
    for it in lido["itens"]:
        comp = comp_de(it["data"])
        if competencia_fechada(con, cnpj, comp):
            st["bloqueados"] += 1
            continue
        chave = _hash(cnpj, it["data"], it["titulo"], _norm(it["fornecedor"]), it["banco"], it["valor"], it["tipo"],
                      _norm(it["historico"]))
        cat, desc = f(it["historico"] or it["fornecedor"])
        atual = con.execute("SELECT * FROM movimento_bancario WHERE chave = ?", (chave,)).fetchone()
        if atual is None:
            con.execute("INSERT INTO movimento_bancario (cnpj, competencia, data, titulo, fornecedor, banco, historico, "
                        "historico_padrao, categoria, os, valor, tipo, situacao, chave, arquivo_origem, linha_arquivo, "
                        "importado_em, importado_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (cnpj, comp, it["data"], it["titulo"], it["fornecedor"], it["banco"], it["historico"], desc, cat,
                         it["os"], it["valor"], it["tipo"], "SEM_DESPESA" if it["tipo"] == "PAGAMENTO" else "IGNORADO",
                         chave, arquivo, it["linha"], agora_txt, quem))
            st["novos"] += 1
        elif atual["categoria"] != cat or atual["historico_padrao"] != desc or atual["arquivo_origem"] != arquivo:
            con.execute("UPDATE movimento_bancario SET categoria = ?, historico_padrao = ?, arquivo_origem = ?, "
                        "linha_arquivo = ? WHERE id = ?", (cat, desc, arquivo, it["linha"], atual["id"]))
            st["atualizados"] += 1
        else:
            st["mantidos"] += 1
        comps.add(comp)
    conc = {"casados": 0, "divergentes": 0, "sem_despesa": 0}
    for comp in sorted(comps):
        for k, n in conciliar(con, cnpj, comp).items():
            conc[k] += n
    st.update(conc)
    st["competencias"] = sorted(comps)
    return st


# --------------------------------------------------------------------------------------------- conciliação
def _tokens_forn(nome: str) -> set:
    return {t for t in util.tokens(nome, ("LTDA", "EIRELI", "ME", "EPP", "SA", "S", "A", "DE", "DA", "DO", "DOS", "DAS",
                                         "E", "COMERCIO", "SERVICOS", "INDUSTRIA")) if len(t) >= 4}


def _baixar(con, linha_id: int, mov, vinculo: str, situacao: str = "CASADO") -> None:
    ref = (f"{mov['banco']} · pago em {mov['data'][8:10]}/{mov['data'][5:7]}/{mov['data'][:4]} · título "
           f"{mov['titulo'] or '—'} · movimento nº {mov['id']} ({mov['arquivo_origem'] or ''}, linha {mov['linha_arquivo']})")
    con.execute("UPDATE despesas_linhas SET movimento_id = ?, data_baixa = ?, valor_pago = ?, referencia_baixa = ?, "
                "vinculo = ? WHERE id = ?", (mov["id"], mov["data"], mov["valor"], ref, vinculo, linha_id))
    con.execute("UPDATE movimento_bancario SET situacao = ?, despesa_linha_id = ? WHERE id = ?", (situacao, linha_id, mov["id"]))


def conciliar(con: sqlite3.Connection, cnpj: str, comp: str) -> Dict[str, int]:
    """Pagamentos da competência ainda sem despesa x linhas em aberto (de qualquer competência aberta do CNPJ)."""
    dias, tol = parametros_conciliacao(con)
    fer = feriados(con)
    abertas = [dict(r) for r in con.execute(
        "SELECT * FROM despesas_linhas WHERE cnpj = ? AND movimento_id IS NULL AND data_baixa IS NULL", (cnpj,))]
    for a in abertas:
        a["_num"], a["_tok"], a["_val"] = so_numero(a["numero"]), _tokens_forn(a["fornecedor"]), dec(a["valor_parcela"])
    abertas = [a for a in abertas if not competencia_fechada(con, cnpj, a["competencia"])]
    st = {"casados": 0, "divergentes": 0, "sem_despesa": 0}
    usados = set()
    movs = con.execute("SELECT * FROM movimento_bancario WHERE cnpj = ? AND competencia = ? AND tipo = 'PAGAMENTO' "
                       "AND situacao IN ('SEM_DESPESA', 'DIVERGENTE') ORDER BY data, id", (cnpj, comp)).fetchall()
    for m in movs:
        dm = dt.date.fromisoformat(m["data"])
        num, val, tok = so_numero(m["titulo"]), dec(m["valor"]), _tokens_forn(m["fornecedor"])

        def na_janela(a) -> bool:
            ref = a["vencimento"]
            if ref:
                return dias_uteis_entre(dt.date.fromisoformat(ref), dm, fer) <= dias
            return not a["emissao"] or a["emissao"] <= m["data"]       # sem vencimento: só não pode pagar antes da emissão
        livres = [a for a in abertas if a["id"] not in usados]
        por_num = [a for a in livres if num and len(num) >= 3 and a["_num"] == num]
        casado = next((a for a in por_num if abs(a["_val"] - val) <= tol), None)
        if casado is None:
            cand = [a for a in livres if abs(a["_val"] - val) <= tol and tok and (tok & a["_tok"]) and na_janela(a)]
            if cand:
                casado = min(cand, key=lambda a: abs((dt.date.fromisoformat(a["vencimento"] or a["emissao"] or m["data"])
                                                      - dm).days))
        if casado is not None:
            _baixar(con, casado["id"], m, "AUTO")
            usados.add(casado["id"])
            st["casados"] += 1
        elif por_num:
            con.execute("UPDATE movimento_bancario SET situacao = 'DIVERGENTE', despesa_linha_id = ? WHERE id = ?",
                        (por_num[0]["id"], m["id"]))
            st["divergentes"] += 1
        else:
            con.execute("UPDATE movimento_bancario SET situacao = 'SEM_DESPESA', despesa_linha_id = NULL WHERE id = ?",
                        (m["id"],))
            st["sem_despesa"] += 1
    return st


def vincular_manual(con: sqlite3.Connection, linha_id: int, mov_id: int) -> None:
    l = con.execute("SELECT * FROM despesas_linhas WHERE id = ?", (linha_id,)).fetchone()
    m = con.execute("SELECT * FROM movimento_bancario WHERE id = ?", (mov_id,)).fetchone()
    if l is None or m is None or l["cnpj"] != m["cnpj"]:
        raise ErroDespesas("Despesa ou movimento não encontrado.")
    exigir_abertas(con, l["cnpj"], [l["competencia"], m["competencia"]])
    if m["tipo"] != "PAGAMENTO":
        raise ErroDespesas("Só pagamentos podem ser vinculados a despesas.")
    if l["movimento_id"] or l["data_baixa"]:
        raise ErroDespesas("Esta despesa já tem baixa. Desvincule antes.")
    if m["situacao"] == "CASADO":
        raise ErroDespesas("Este pagamento já está vinculado a outra despesa.")
    _baixar(con, linha_id, m, "MANUAL")


def desvincular(con: sqlite3.Connection, linha_id: int) -> None:
    l = con.execute("SELECT * FROM despesas_linhas WHERE id = ?", (linha_id,)).fetchone()
    if l is None:
        raise ErroDespesas("Despesa não encontrada.")
    exigir_abertas(con, l["cnpj"], [l["competencia"]])
    if l["movimento_id"]:
        con.execute("UPDATE movimento_bancario SET situacao = 'SEM_DESPESA', despesa_linha_id = NULL WHERE id = ?",
                    (l["movimento_id"],))
    con.execute("UPDATE despesas_linhas SET movimento_id = NULL, data_baixa = NULL, valor_pago = NULL, "
                "referencia_baixa = NULL, vinculo = NULL WHERE id = ?", (linha_id,))


def candidatos(con: sqlite3.Connection, mov, limite: int = 5) -> list:
    """Despesas em aberto sugeridas para um pagamento sem despesa (valor próximo ou mesmo fornecedor)."""
    _dias, tol = parametros_conciliacao(con)
    val, tok = dec(mov["valor"]), _tokens_forn(mov["fornecedor"])
    lista = []
    for a in con.execute("SELECT * FROM despesas_linhas WHERE cnpj = ? AND movimento_id IS NULL AND data_baixa IS NULL",
                         (mov["cnpj"],)):
        perto = abs(dec(a["valor_parcela"]) - val) <= max(tol, Decimal("0.05"))
        mesmo = bool(tok & _tokens_forn(a["fornecedor"]))
        if perto or mesmo:
            lista.append((0 if perto and mesmo else (1 if perto else 2), abs(dec(a["valor_parcela"]) - val), a))
    return [a for _p, _d, a in sorted(lista, key=lambda x: (x[0], x[1]))[:limite]]


# --------------------------------------------------------------------------------------------- consultas e totais
FILTROS_RAPIDOS = {"ABERTAS": "Despesas em aberto", "PAGAS": "Despesas pagas", "SEM_DESPESA": "Saídas bancárias sem despesa",
                   "DIVERGENTES": "Pagamentos com valor divergente"}


def linhas(con: sqlite3.Connection, cnpj: str, comp: str = "", busca: str = "", natureza: str = "",
           situacao: str = "", rapido: str = "") -> List[Dict]:
    sql, args = "SELECT * FROM despesas_linhas WHERE cnpj = ?", [cnpj]
    if comp:
        sql += " AND competencia = ?"
        args.append(comp)
    if natureza:
        sql += " AND natureza = ?"
        args.append(natureza)
    if situacao:
        sql += " AND situacao = ?"
        args.append(situacao)
    if rapido == "ABERTAS":
        sql += " AND movimento_id IS NULL AND data_baixa IS NULL"
    elif rapido == "PAGAS":
        sql += " AND (movimento_id IS NOT NULL OR data_baixa IS NOT NULL)"
    out = [dict(r) for r in con.execute(sql + " ORDER BY competencia, emissao, fornecedor COLLATE NOCASE", args)]
    b = _norm(busca)
    if b:
        out = [r for r in out if b in _norm(f"{r['fornecedor']} {r['numero']} {r['natureza']} {r['cnpj_fornecedor']}")]
    return out


def movimentos(con: sqlite3.Connection, cnpj: str, comp: str = "", situacao: str = "", busca: str = "") -> List[Dict]:
    sql, args = "SELECT * FROM movimento_bancario WHERE cnpj = ?", [cnpj]
    if comp:
        sql += " AND competencia = ?"
        args.append(comp)
    if situacao:
        sql += " AND situacao = ?"
        args.append(situacao)
    out = [dict(r) for r in con.execute(sql + " ORDER BY data, id", args)]
    b = _norm(busca)
    if b:
        out = [r for r in out if b in _norm(f"{r['fornecedor']} {r['titulo']} {r['historico']} {r['banco']}")]
    return out


def totais(lista: List[Dict]) -> Dict[str, Decimal]:
    prov = sum((dec(l["valor_parcela"]) for l in lista), Decimal(0))
    pago = sum((dec(l["valor_pago"]) for l in lista if l["data_baixa"]), Decimal(0))
    pend = sum((dec(l["valor_parcela"]) for l in lista if not l["data_baixa"]), Decimal(0))
    return {"provisionado": prov, "pago": pago, "pendente": pend, "qtd": len(lista),
            "qtd_pagas": sum(1 for l in lista if l["data_baixa"]), "qtd_abertas": sum(1 for l in lista if not l["data_baixa"])}


def competencias(con: sqlite3.Connection, cnpj: str) -> List[str]:
    comps = {r["competencia"] for r in con.execute("SELECT DISTINCT competencia FROM despesas_linhas WHERE cnpj = ? "
                                                   "UNION SELECT DISTINCT competencia FROM movimento_bancario WHERE cnpj = ?",
                                                   (cnpj, cnpj))}
    return sorted(comps, reverse=True)


# --------------------------------------------------------------------------------------------- exportação
def exportar_excel(con: sqlite3.Connection, cnpj: str, comp: str, modelo: Path, emitido: str, caminho_saida=None) -> bytes:
    """Planilha no layout final da Despesas (modelo) com as baixas preenchidas + abas Totais e Exceções."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    lista = linhas(con, cnpj, comp)
    if not lista:
        raise ErroDespesas(f"Não há linhas da competência {comp_br(comp)} no sistema.")
    # base: a Despesas gerada pela execução mais recente da competência (mesmo layout); senão o modelo vazio
    exe_arq = con.execute("SELECT a.execucao_id, a.caminho FROM execucao_arquivos a JOIN execucao_competencias c "
                          "ON c.execucao_id = a.execucao_id AND c.vigente = 1 AND c.cnpj = ? AND c.competencia = ? "
                          "WHERE a.papel = 'SAIDA' AND a.nome LIKE 'Despesas%' AND a.tipo = ? ORDER BY a.id DESC LIMIT 1",
                          (cnpj, f"{comp[5:7]}/{comp[:4]}", comp)).fetchone()
    wb = None
    if exe_arq is not None:
        caminho = caminho_saida(exe_arq["execucao_id"], exe_arq["caminho"]) if caminho_saida else None
        if caminho is not None and caminho.is_file():
            wb = openpyxl.load_workbook(caminho)
    if wb is None:
        wb = openpyxl.load_workbook(modelo)
    ws = wb.worksheets[0]
    cab = {str(c.value).strip(): c.column for c in ws[1] if c.value}
    por_chave = {l["chave"]: l for l in lista}
    ocorr: Dict[tuple, int] = {}
    preenchidas = set()
    if ws.max_row > 1 and "Número" in cab:
        for r in range(2, ws.max_row + 1):
            g = lambda nome: ws.cell(r, cab[nome]).value if nome in cab else None  # noqa: E731
            valor = g("Valor parcela")
            if valor in (None, ""):
                continue
            emissao = data_iso(g("Data emissão"))
            base = (comp, so_numero(g("Número")), _norm(g("Razão social fornecedor")), emissao, txt2(valor))
            ocorr[base] = ocorr.get(base, 0) + 1
            l = por_chave.get(chave_linha(cnpj, comp, g("Número"), g("Razão social fornecedor"), emissao, valor, ocorr[base]))
            if not l or not l["data_baixa"]:
                continue
            preenchidas.add(l["id"])
            for nome, v in (("Valor pago", float(dec(l["valor_pago"])) if l["valor_pago"] else None),
                            ("Data baixa", dt.date.fromisoformat(l["data_baixa"])),
                            ("Data débito", dt.date.fromisoformat(l["data_baixa"])),
                            ("Hist. Baixa", l["referencia_baixa"])):
                if nome in cab and ws.cell(r, cab[nome]).value in (None, ""):
                    ws.cell(r, cab[nome]).value = v
    # totais
    t = wb.create_sheet("Totais")
    tot = totais(lista)
    t.append([f"Conciliação de Despesas - competência {comp_br(comp)}", "", "", f"Exportado por {emitido}"])
    t.append([])
    t.append(["Natureza", "Provisionado (R$)", "Pago (R$)", "Pendente (R$)", "Linhas", "Pagas", "Em aberto"])
    nats: Dict[str, List[Dict]] = {}
    for l in lista:
        nats.setdefault(l["natureza"] or "(sem natureza)", []).append(l)
    for nat in sorted(nats):
        x = totais(nats[nat])
        t.append([nat, float(x["provisionado"]), float(x["pago"]), float(x["pendente"]), x["qtd"], x["qtd_pagas"], x["qtd_abertas"]])
    t.append(["TOTAL GERAL", float(tot["provisionado"]), float(tot["pago"]), float(tot["pendente"]), tot["qtd"],
              tot["qtd_pagas"], tot["qtd_abertas"]])
    for c in t[3]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="13315C")
    for c in t[t.max_row]:
        c.font = Font(bold=True)
    for row in t.iter_rows(min_row=4, min_col=2, max_col=4):
        for c in row:
            c.number_format = "#,##0.00"
    t.column_dimensions["A"].width = 46
    for col in "BCD":
        t.column_dimensions[col].width = 18
    # exceções
    e = wb.create_sheet("Excecoes")
    e.append(["Tipo", "Data", "Título/Número", "Fornecedor", "Banco", "Valor (R$)", "Situação", "Histórico"])
    for m in movimentos(con, cnpj, comp):
        if m["tipo"] == "PAGAMENTO" and m["situacao"] in ("SEM_DESPESA", "DIVERGENTE"):
            e.append(["Saída bancária sem despesa" if m["situacao"] == "SEM_DESPESA" else "Pagamento com valor divergente",
                      m["data"], m["titulo"], m["fornecedor"], m["banco"], float(dec(m["valor"])), m["situacao"], m["historico"]])
    for l in lista:
        if not l["data_baixa"]:
            e.append(["Despesa em aberto", l["vencimento"] or l["emissao"], l["numero"], l["fornecedor"], "",
                      float(dec(l["valor_parcela"])), l["situacao"], l["natureza"]])
    for c in e[1]:
        c.font = Font(bold=True)
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()
