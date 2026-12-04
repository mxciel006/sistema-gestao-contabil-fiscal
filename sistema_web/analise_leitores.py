"""Leitura dos arquivos da aba Análise (04/12/2026, pedido do usuário; só Admin).

Reconhece o tipo pelo CONTEÚDO, nunca pelo nome:
  RAZAO / LANCAMENTOS   relatórios do ERP (parse_razao / parse_lancamentos do motor, sem alteração)
  BALANCETE             Balancete do ERP COM saldos (Saldo Anterior / Débito / Crédito / Saldo Atual)
  PLANO                 Balancete do ERP só com o plano (Código / Classificação / Descrição)
  EXTRATO_OFX           extrato bancário OFX (SGML 1.x ou XML 2.x)
  EXTRATO               extrato bancário em CSV/XLS/XLSX (Data + Histórico + Valor ou Crédito/Débito)
  MOVIMENTO             movimento do sistema financeiro da Empresa Demo (despesas_dados.ler_movimento)
Planilha sem leiaute reconhecido volta como PRECISA_MAPEAR (prévia de 10 linhas) e é lida de novo com o mapeamento
escolhido na tela. Valores sempre em CENTAVOS inteiros (Decimal), sem ponto flutuante.

Decisões do usuário: CNPJ do cabeçalho do ERP deve ser o da empresa escolhida (senão recusa); OFX e extrato não
trazem CNPJ e ficam na empresa escolhida. O rodapé do Balancete (nomes/CPF dos signatários) NÃO é lido.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
import tempfile
import uuid
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from despesas_auto import leitores as L
from despesas_auto import util

EXTENSOES = {".xls", ".xlsx", ".xlsm", ".ods", ".csv", ".txt", ".ofx"}
LIMITE_PREVIA = 10
TIPOS = {"RAZAO": "Razão", "LANCAMENTOS": "Lançamentos", "BALANCETE": "Balancete", "PLANO": "Plano de contas",
         "EXTRATO_OFX": "Extrato (OFX)", "EXTRATO": "Extrato (planilha)", "MOVIMENTO": "Movimento financeiro"}
CAMPOS_MAPA = {
    "EXTRATO": {"data": "Data", "descricao": "Histórico / descrição", "valor": "Valor (com sinal)",
                "credito": "Crédito / entrada", "debito": "Débito / saída", "documento": "Documento"},
    "LANCAMENTOS": {"data": "Data", "debito": "Conta débito", "credito": "Conta crédito", "valor": "Valor",
                    "historico": "Histórico", "numero": "Nº do lançamento"},
}


class ErroAnalise(ValueError):
    pass


@dataclass
class Leitura:
    tipo: str = ""
    cnpj: str = ""
    empresa_nome: str = ""
    periodo_ini: Optional[str] = None          # AAAA-MM-DD
    periodo_fim: Optional[str] = None
    contas: List[Dict[str, Any]] = field(default_factory=list)       # plano (codigo, classificacao, descricao, analitica)
    saldos: List[Dict[str, Any]] = field(default_factory=list)       # codigo, anterior, debito, credito, atual
    lancamentos: List[Dict[str, Any]] = field(default_factory=list)  # data, numero, debito, credito, valor, historico
    extrato: List[Dict[str, Any]] = field(default_factory=list)      # data, valor (com sinal), descricao, documento, fitid, conta
    conta_bancaria: Dict[str, str] = field(default_factory=dict)     # banco, agencia, conta (OFX)
    avisos: List[str] = field(default_factory=list)
    previa: Dict[str, Any] = field(default_factory=dict)             # PRECISA_MAPEAR: colunas, linhas, cabecalho


# ------------------------------------------------------------------------------------------------ valores
def centavos(v) -> Optional[int]:
    """Célula -> centavos (int). Aceita número, '1.234,56', '1,234.56', '-10,00', '(10,00)', '10,00 D/C'."""
    if v is None or v == "" or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        if isinstance(v, float) and v != v:
            return None
        d = Decimal(repr(float(v)))
    else:
        s = str(v).strip().upper().replace("R$", "").replace("\xa0", "").replace(" ", "")
        if not s:
            return None
        sinal = 1
        if s.endswith("D") or s.endswith("-"):
            sinal, s = -1, s[:-1]
        elif s.endswith("C") or s.endswith("+"):
            s = s[:-1]
        if s.startswith("(") and s.endswith(")"):
            sinal, s = -sinal, s[1:-1]
        if s.startswith("-"):
            sinal, s = -sinal, s[1:]
        elif s.startswith("+"):
            s = s[1:]
        if "," in s and "." in s:
            s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
        elif "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif s.count(".") > 1:
            s = s.replace(".", "")
        if not re.fullmatch(r"\d+(\.\d+)?", s):
            return None
        try:
            d = Decimal(s) * sinal
        except InvalidOperation:
            return None
    return int((d * 100).quantize(Decimal("1"), ROUND_HALF_UP))


def _data(v) -> Optional[dt.date]:
    if isinstance(v, (dt.date, dt.datetime)):
        return util.to_date(v)
    if isinstance(v, str):
        s = v.strip()
        m = re.match(r"^(\d{2}/\d{2}/\d{4})", s)
        return util.to_date(m.group(1) if m else s)
    if isinstance(v, (int, float)):
        return util.to_date(v)
    return None


def _iso(d: Optional[dt.date]) -> Optional[str]:
    return d.isoformat() if d else None


def _texto(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _periodo(itens: List[Dict[str, Any]], leitura: Leitura) -> None:
    datas = [i["data"] for i in itens if i.get("data")]
    if datas and not leitura.periodo_ini:
        leitura.periodo_ini, leitura.periodo_fim = min(datas), max(datas)


# ------------------------------------------------------------------------------------------------ ERP
def _cabecalho(g, leitura: Leitura) -> None:
    cab = L.ler_cabecalho_erp(g.linhas)
    leitura.cnpj = util.so_digitos(cab.cnpj or "")
    leitura.empresa_nome = cab.empresa or ""
    leitura.periodo_ini, leitura.periodo_fim = _iso(cab.periodo_ini), _iso(cab.periodo_fim)


def _classif_por_recuo(itens: List[Tuple[int, int]]) -> Dict[int, str]:
    """Balancete sem a coluna Classificação (outro modelo do ERP): a hierarquia está só no recuo da descrição.
    itens = [(código, nº de espaços à esquerda)] na ordem do relatório -> código: classificação montada (1, 1.1, ...)."""
    niveis = sorted({r for _c, r in itens})
    contador: List[int] = []
    out = {}
    for cod, recuo in itens:
        nivel = niveis.index(recuo)
        contador = contador[:nivel + 1]
        while len(contador) < nivel + 1:
            contador.append(0)
        contador[nivel] += 1
        out[cod] = ".".join(str(x or 1) for x in contador)
    return out


def parse_balancete_saldos(g) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Balancete do ERP: plano (sempre) + saldos (quando o relatório traz as 4 colunas). Credor vem negativo.
    Sem a coluna Classificação, a hierarquia vem do recuo da descrição (_classif_por_recuo)."""
    h = L._acha_cabecalho(g.linhas, ["CODIGO", "CLASSIFICACAO"])
    sem_classif = h is None
    if sem_classif:
        h = L._acha_cabecalho(g.linhas, ["CODIGO", "DESCRICAO DA CONTA"])
        if h is None:
            h = L._acha_cabecalho(g.linhas, ["CODIGO", "DESCRICAO"])
    if h is None:
        raise ErroAnalise("cabeçalho 'Código / Descrição da conta' não encontrado no balancete")
    cab = g.linhas[h]
    textos = L._textos_linha(cab)
    desc_alvo = "DESCRICAO DA CONTA" if "DESCRICAO DA CONTA" in textos else "DESCRICAO"
    nomes = {"codigo": "CODIGO", "classif": "CLASSIFICACAO", "desc": desc_alvo, "ant": "SALDO ANTERIOR",
             "deb": "DEBITO", "cred": "CREDITO", "atual": "SALDO ATUAL"}
    fx = L._faixas(cab, nomes)
    com_saldo = all(k in fx for k in ("ant", "deb", "cred", "atual"))
    contas, saldos = [], []
    vistos = set()
    recuos: List[Tuple[int, int]] = []
    for ln in g.linhas[h + 1:]:
        cod = util.codigo_conta(L._valor(ln, fx.get("codigo")))
        if sem_classif:
            bruto = L._valor(ln, fx.get("desc"))
            if cod is None or not isinstance(bruto, str) or not bruto.strip():
                continue
            cl = ""
        else:
            bruto = L._valor(ln, fx.get("desc"))
            cl = L._valor(ln, fx.get("classif"))
            if cod is None or not isinstance(cl, str) or not re.fullmatch(r"\d+(\.\d+)*", cl.strip()):
                continue
        if cod in vistos:
            continue
        vistos.add(cod)
        if sem_classif:
            recuos.append((cod, len(bruto) - len(bruto.lstrip(" "))))
        contas.append({"codigo": cod, "classificacao": cl.strip(), "descricao": str(bruto or "").strip()})
        if com_saldo:
            valores = {k: centavos(L._valor(ln, fx[k])) for k in ("ant", "deb", "cred", "atual")}
            saldos.append({"codigo": cod, "anterior": valores["ant"] or 0, "debito": valores["deb"] or 0,
                           "credito": valores["cred"] or 0, "atual": valores["atual"] or 0})
    if sem_classif:
        montada = _classif_por_recuo(recuos)
        for c in contas:
            c["classificacao"] = montada[c["codigo"]]
    prefixos = {c["classificacao"].rsplit(".", 1)[0] for c in contas if "." in c["classificacao"]}
    for c in contas:
        c["analitica"] = c["classificacao"] not in prefixos
    return contas, saldos


def _lanc_dict(l) -> Dict[str, Any]:
    return {"data": l.data.isoformat(), "numero": l.numero or "", "debito": l.debito or 0, "credito": l.credito or 0,
            "valor": centavos(l.valor) or 0, "historico": (l.historico or "").strip()}


def _parse_razao_sem_numero(g) -> Tuple[List[Dict[str, Any]], int]:
    """Razão do ERP no modelo SEM a coluna Número. O motor descarta repetições pelo número; aqui, sem ele, o
    mesmo lançamento aparece na conta debitada e na creditada: conta-se quantas vezes aparece de cada lado e fica o
    maior (dois lançamentos idênticos no mesmo dia continuam dois). Sem contrapartida: um lado por linha."""
    h = L._acha_cabecalho(g.linhas, ["DATA", "HISTORICO", "DEBITO", "CREDITO", "SALDO"])
    fx = L._faixas(g.linhas[h], {"data": "DATA", "hist": "HISTORICO", "cp": "CTA C PART", "deb": "DEBITO",
                                 "cred": "CREDITO"})
    if not all(k in fx for k in ("data", "hist", "deb", "cred")):
        raise ErroAnalise("colunas Data / Histórico / Débito / Crédito do Razão não encontradas")
    c_deb, c_cred = fx["deb"][0], fx["cred"][0]
    c_cp = fx["cp"][0] if "cp" in fx else None
    lado_d: Dict[tuple, int] = defaultdict(int)
    lado_c: Dict[tuple, int] = defaultdict(int)
    hist_de: Dict[tuple, str] = {}
    ordem: List[tuple] = []
    um_lado: List[Dict[str, Any]] = []
    conta = None
    for ln in g.linhas[h + 1:]:
        if ln and isinstance(ln[0], str) and ln[0].strip().startswith("Conta:"):
            conta = next((util.codigo_conta(v) for v in ln[1:4] if isinstance(v, (int, float))), None)
            continue
        if conta is None or not ln or not isinstance(ln[0], (dt.date, dt.datetime)):
            continue
        data = util.to_date(ln[0])
        deb = centavos(ln[c_deb]) if c_deb < len(ln) else None
        cred = centavos(ln[c_cred]) if c_cred < len(ln) else None
        valor, lado = (deb, "D") if deb else ((cred, "C") if cred else (None, ""))
        if not valor:
            continue
        hist = " ".join(str(v).strip() for v in ln[fx["hist"][0]:fx["hist"][1]] if isinstance(v, str) and v.strip())
        cp = util.codigo_conta(ln[c_cp]) if c_cp is not None and c_cp < len(ln) else None
        if cp:
            d, c = (conta, cp) if lado == "D" else (cp, conta)
            chave = (data.isoformat(), d, c, valor)
            if chave not in hist_de:
                hist_de[chave] = hist
                ordem.append(chave)
            (lado_d if lado == "D" else lado_c)[chave] += 1
        else:
            um_lado.append({"data": data.isoformat(), "numero": "", "debito": conta if lado == "D" else 0,
                            "credito": conta if lado == "C" else 0, "valor": valor, "historico": hist})
    out = []
    for chave in ordem:
        for _ in range(max(lado_d[chave], lado_c[chave])):
            out.append({"data": chave[0], "numero": "", "debito": chave[1], "credito": chave[2], "valor": chave[3],
                        "historico": hist_de[chave]})
    out += um_lado
    out.sort(key=lambda l: l["data"])
    return out, len(um_lado)


def _ler_erp(g, topo: set) -> Optional[Leitura]:
    if "BALANCETE" in topo or "PLANO DE CONTAS" in topo:
        contas, saldos = parse_balancete_saldos(g)
        if not contas:
            return None
        lt = Leitura(tipo="BALANCETE" if saldos else "PLANO", contas=contas, saldos=saldos)
        if L._acha_cabecalho(g.linhas, ["CODIGO", "CLASSIFICACAO"]) is None:
            lt.avisos.append("Balancete sem a coluna Classificação: a hierarquia das contas foi montada pelo recuo das "
                             "descrições.")
        _cabecalho(g, lt)
        if saldos and not (lt.periodo_ini and lt.periodo_fim):
            raise ErroAnalise("o Balancete não informa o período (linha 'Período:' do cabeçalho)")
        return lt
    if "RAZAO" in topo and "LANCAMENTOS" not in topo:
        h = L._acha_cabecalho(g.linhas, ["DATA", "HISTORICO", "DEBITO", "CREDITO", "SALDO"])
        if h is not None and "NUMERO" not in L._textos_linha(g.linhas[h]):
            lancs, um_lado = _parse_razao_sem_numero(g)
            lt = Leitura(tipo="RAZAO", lancamentos=lancs)
            lt.avisos.append("Razão sem a coluna Número: o mesmo lançamento foi reconhecido nas duas contas pela data, "
                             "contas e valor.")
            if um_lado:
                lt.avisos.append(f"{um_lado} linha(s) sem contrapartida: gravadas um lado por linha.")
        else:
            lancs_m, tot = L.parse_razao(g)
            lt = Leitura(tipo="RAZAO", lancamentos=[_lanc_dict(x) for x in lancs_m])
            if tot.get("partidas_multiplas"):
                lt.avisos.append(f"{tot['partidas_multiplas']} lançamento(s) de partida múltipla sem contrapartida "
                                 "única: gravados um lado por linha.")
        _cabecalho(g, lt)
        if not lt.lancamentos:
            if not (lt.periodo_ini and lt.periodo_fim):
                return None
            lt.avisos.append("Razão sem lançamentos no período: só o período foi registrado.")
            return lt
        if not (lt.periodo_ini and lt.periodo_fim):
            _periodo(lt.lancamentos, lt)
        return lt
    if "LANCAMENTOS" in topo:
        lancs, _tot = L.parse_lancamentos(g)
        if not lancs:
            return None
        lt = Leitura(tipo="LANCAMENTOS", lancamentos=[_lanc_dict(x) for x in lancs])
        _cabecalho(g, lt)
        _periodo(lt.lancamentos, lt)
        return lt
    return None


# ------------------------------------------------------------------------------------------------ OFX
_RE_OFX_TAG = r"<{tag}>\s*([^<\r\n]*)"


def _ofx_campo(bloco: str, tag: str) -> str:
    m = re.search(_RE_OFX_TAG.format(tag=tag), bloco, re.I)
    return m.group(1).strip() if m else ""


def _ofx_data(s: str) -> Optional[dt.date]:
    m = re.match(r"(\d{4})(\d{2})(\d{2})", s or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def ler_ofx(conteudo: bytes) -> Leitura:
    if b"<!DOCTYPE" in conteudo.upper() or b"<!ENTITY" in conteudo.upper():
        raise ErroAnalise("OFX com DOCTYPE/ENTITY não é aceito")
    texto = None
    for enc in ("utf-8-sig", "cp1252"):
        try:
            texto = conteudo.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if texto is None or "<OFX>" not in texto.upper():
        raise ErroAnalise("arquivo OFX inválido (marca <OFX> não encontrada)")
    texto = texto[texto.upper().index("<OFX>"):]
    lt = Leitura(tipo="EXTRATO_OFX")
    conta = re.search(r"<(BANKACCTFROM|CCACCTFROM)>(.*?)</\1>", texto, re.I | re.S)
    if conta:
        b = conta.group(2)
        lt.conta_bancaria = {"banco": _ofx_campo(b, "BANKID"), "agencia": _ofx_campo(b, "BRANCHID"),
                             "conta": _ofx_campo(b, "ACCTID")}
    else:
        b = texto
        lt.conta_bancaria = {"banco": _ofx_campo(b, "BANKID"), "agencia": _ofx_campo(b, "BRANCHID"),
                             "conta": _ofx_campo(b, "ACCTID")}
    blocos = re.findall(r"<STMTTRN>(.*?)(?=</STMTTRN>|<STMTTRN>|</BANKTRANLIST>)", texto, re.I | re.S)
    for bl in blocos:
        data = _ofx_data(_ofx_campo(bl, "DTPOSTED"))
        valor = centavos(_ofx_campo(bl, "TRNAMT"))
        if not data or valor is None or valor == 0:
            continue
        memo = _ofx_campo(bl, "MEMO")
        nome = _ofx_campo(bl, "NAME")
        desc = memo if not nome or nome.upper() in memo.upper() else (f"{nome} - {memo}" if memo else nome)
        lt.extrato.append({"data": data.isoformat(), "valor": valor, "descricao": desc[:300],
                           "documento": (_ofx_campo(bl, "CHECKNUM") or _ofx_campo(bl, "REFNUM"))[:60],
                           "fitid": _ofx_campo(bl, "FITID")[:120]})
    if not lt.extrato:
        raise ErroAnalise("o OFX não tem transações com data e valor")
    ini, fim = _ofx_data(_ofx_campo(texto, "DTSTART")), _ofx_data(_ofx_campo(texto, "DTEND"))
    if ini and fim and ini <= fim:
        lt.periodo_ini, lt.periodo_fim = ini.isoformat(), fim.isoformat()
    _periodo(lt.extrato, lt)
    if lt.periodo_ini and lt.periodo_fim:   # transações fora do período declarado: considera as datas reais
        datas = [x["data"] for x in lt.extrato]
        lt.periodo_ini, lt.periodo_fim = min(lt.periodo_ini, min(datas)), max(lt.periodo_fim, max(datas))
    return lt


# ------------------------------------------------------------------------------------------------ planilhas
_SIN = {
    "data": {"DATA", "DATA LANCAMENTO", "DATA DO LANCAMENTO", "DATA MOVIMENTO", "DT LANCAMENTO", "DATA MOV",
             "DATA OPERACAO", "DT"},
    "descricao": {"HISTORICO", "DESCRICAO", "LANCAMENTO", "MEMO", "DESCRICAO DO LANCAMENTO", "HISTORICO DO LANCAMENTO",
                  "ESTABELECIMENTO", "DETALHES"},
    "valor": {"VALOR", "VALOR R", "VALOR RS", "QUANTIA", "MONTANTE"},
    "credito": {"CREDITO", "CREDITOS", "ENTRADA", "ENTRADAS", "RECEBIMENTOS", "VALOR CREDITO"},
    "debito": {"DEBITO", "DEBITOS", "SAIDA", "SAIDAS", "PAGAMENTOS", "VALOR DEBITO"},
    "documento": {"DOCUMENTO", "DOC", "N DOCUMENTO", "NUMERO DOCUMENTO", "NR DOCUMENTO", "DOCTO"},
    "dc": {"D C", "TIPO", "C D", "NATUREZA"},
}


def _norm(v) -> str:
    return util.norm_txt(v) if isinstance(v, str) else ""


def _acha_extrato(linhas: List[list]) -> Optional[Tuple[int, Dict[str, int]]]:
    for i, ln in enumerate(linhas[:30]):
        cols: Dict[str, int] = {}
        for c, v in enumerate(ln):
            t = _norm(v)
            for campo, nomes in _SIN.items():
                if t in nomes and campo not in cols:
                    cols[campo] = c
                    break
        if "data" in cols and "descricao" in cols and ("valor" in cols or "credito" in cols or "debito" in cols):
            return i, cols
    return None


def _extrato_de_linhas(linhas: List[list], h: int, cols: Dict[str, int], lt: Leitura) -> None:
    def v(r, k):
        i = cols.get(k)
        return r[i] if i is not None and 0 <= i < len(r) else None
    ignoradas = 0
    for r in linhas[h + 1:]:
        d = _data(v(r, "data"))
        desc = _texto(v(r, "descricao"))
        if not d:
            continue
        if re.match(r"^\s*(SALDO|S A L D O)\b", util.sem_acentos(desc).upper()):
            ignoradas += 1
            continue
        if "valor" in cols:
            valor = centavos(v(r, "valor"))
            dc = _norm(v(r, "dc")) if "dc" in cols else ""
            if valor is not None and dc[:1] == "D" and valor > 0:
                valor = -valor
            elif valor is not None and dc[:1] == "C" and valor < 0:
                valor = -valor
        else:
            cr, db = centavos(v(r, "credito")), centavos(v(r, "debito"))
            valor = abs(cr) if cr else (-abs(db) if db else None)
        if not valor:
            continue
        lt.extrato.append({"data": d.isoformat(), "valor": valor, "descricao": desc[:300],
                           "documento": _texto(v(r, "documento"))[:60], "fitid": ""})
    if ignoradas:
        lt.avisos.append(f"{ignoradas} linha(s) de saldo ignorada(s).")


def _lanc_de_linhas(linhas: List[list], h: int, cols: Dict[str, int], lt: Leitura) -> None:
    def v(r, k):
        i = cols.get(k)
        return r[i] if i is not None and 0 <= i < len(r) else None
    sem_conta = 0
    for r in linhas[h + 1:]:
        d = _data(v(r, "data"))
        valor = centavos(v(r, "valor"))
        if not d or not valor:
            continue
        deb, cred = util.codigo_conta(v(r, "debito")) or 0, util.codigo_conta(v(r, "credito")) or 0
        if not deb and not cred:
            sem_conta += 1
            continue
        lt.lancamentos.append({"data": d.isoformat(), "numero": _texto(v(r, "numero"))[:30], "debito": deb,
                               "credito": cred, "valor": valor, "historico": _texto(v(r, "historico"))[:500]})
    if sem_conta:
        lt.avisos.append(f"{sem_conta} linha(s) sem conta de débito nem de crédito ignorada(s).")


def assinatura(linhas: List[list], h: int) -> str:
    """Assinatura das colunas do cabeçalho (para lembrar o mapeamento de planilhas do mesmo leiaute)."""
    return "|".join(_norm(v) for v in linhas[h]) if 0 <= h < len(linhas) else ""


def _previa(linhas: List[list]) -> Dict[str, Any]:
    h = 0
    for i, ln in enumerate(linhas[:30]):     # cabeçalho provável: 1ª linha com 3+ textos
        if sum(1 for v in ln if isinstance(v, str) and v.strip()) >= 3:
            h = i
            break
    largura = min(max((len(l) for l in linhas[:h + LIMITE_PREVIA + 1]), default=0), 40)
    cab = [(_texto(v) or f"Coluna {c + 1}") for c, v in enumerate((linhas[h] + [""] * largura)[:largura])] \
        if linhas else []
    corpo = [[_texto(v)[:60] if not isinstance(v, (dt.date, dt.datetime)) else v.strftime("%d/%m/%Y")
              for v in (r + [""] * largura)[:largura]] for r in linhas[h + 1:h + 1 + LIMITE_PREVIA]]
    return {"cabecalho_linha": h, "colunas": cab, "linhas": corpo, "assinatura": assinatura(linhas, h)}


def aplicar_mapeamento(linhas: List[list], mapa: Dict[str, Any]) -> Leitura:
    tipo = mapa.get("tipo")
    if tipo not in CAMPOS_MAPA:
        raise ErroAnalise("tipo do mapeamento inválido")
    try:
        h = int(mapa.get("cabecalho_linha", 0))
        cols = {k: int(v) for k, v in (mapa.get("colunas") or {}).items() if k in CAMPOS_MAPA[tipo] and v not in ("", None)}
    except (TypeError, ValueError):
        raise ErroAnalise("mapeamento inválido") from None
    if "data" not in cols:
        raise ErroAnalise("informe a coluna da Data")
    lt = Leitura(tipo=tipo)
    if tipo == "EXTRATO":
        if "valor" not in cols and "credito" not in cols and "debito" not in cols:
            raise ErroAnalise("informe a coluna do Valor (ou de Crédito/Débito)")
        cols.setdefault("descricao", -1)
        _extrato_de_linhas(linhas, h, cols, lt)
        if not lt.extrato:
            raise ErroAnalise("nenhuma linha com data e valor com esse mapeamento")
        _periodo(lt.extrato, lt)
    else:
        if "valor" not in cols or ("debito" not in cols and "credito" not in cols):
            raise ErroAnalise("informe as colunas de Valor e das contas de Débito/Crédito")
        _lanc_de_linhas(linhas, h, cols, lt)
        if not lt.lancamentos:
            raise ErroAnalise("nenhuma linha com data, valor e conta com esse mapeamento")
        _periodo(lt.lancamentos, lt)
    lt.avisos.append("Lido pelo mapeamento de colunas informado na tela.")
    return lt


def _eh_movimento(linhas: List[list]) -> bool:
    for r in linhas[:20]:
        t = {_norm(c) for c in r if isinstance(c, str)}
        if {"DATA", "BANCO", "SALDO"} <= t and ("TITULO" in t or "APELIDO" in t):
            return True
    return False


def _ler_movimento(conteudo: bytes) -> Leitura:
    from . import despesas_dados
    try:
        mov = despesas_dados.ler_movimento(conteudo)
    except despesas_dados.ErroDespesas as exc:
        raise ErroAnalise(str(exc)) from None
    lt = Leitura(tipo="MOVIMENTO")
    for it in mov["itens"]:
        valor = centavos(it["valor"]) or 0
        desc = " - ".join(x for x in (it["fornecedor"], it["historico"]) if x)
        lt.extrato.append({"data": it["data"], "valor": valor if it["tipo"] == "RECEBIMENTO" else -valor,
                           "descricao": desc[:300], "documento": it["titulo"][:60], "fitid": "",
                           "conta": it["banco"] or "Sem banco"})
    if mov["resumo"].get("duplicadas"):
        lt.avisos.append(f"{mov['resumo']['duplicadas']} linha(s) repetida(s) no arquivo descartada(s).")
    _periodo(lt.extrato, lt)
    return lt


# ------------------------------------------------------------------------------------------------ entrada
def _grades(nome: str, conteudo: bytes):
    """Grava num temporário único (o leitor do motor trabalha com caminho) e devolve as grades."""
    ext = Path(nome).suffix.lower()
    pasta = Path(tempfile.gettempdir()) / f"sgcf_analise_{uuid.uuid4().hex[:12]}"
    pasta.mkdir(parents=True, exist_ok=True)
    tmp = pasta / f"arquivo{ext}"
    tmp.write_bytes(conteudo)
    try:
        return L.ler_arquivo(tmp)
    except L.ErroLeitura as exc:
        raise ErroAnalise(str(exc)) from None
    finally:
        tmp.unlink(missing_ok=True)
        try:
            pasta.rmdir()
        except OSError:
            pass


def ler(nome: str, conteudo: bytes, mapa: Optional[Dict[str, Any]] = None) -> Leitura:
    """Lê um arquivo enviado. Devolve a Leitura (tipo PRECISA_MAPEAR com a prévia, se não reconheceu)."""
    ext = Path(nome).suffix.lower()
    if ext not in EXTENSOES:
        raise ErroAnalise(f"extensão '{ext or '(sem extensão)'}' não suportada: envie .xls, .xlsx, .csv, .txt ou .ofx")
    if not conteudo:
        raise ErroAnalise("arquivo vazio")
    cabeca = conteudo[:2000].lstrip().upper()
    if ext == ".ofx" or b"OFXHEADER" in cabeca or cabeca.startswith(b"<OFX>") or b"<OFX>" in cabeca:
        return ler_ofx(conteudo)
    grades = _grades(nome, conteudo)
    if not grades or not any(g.linhas for g in grades):
        raise ErroAnalise("o arquivo não tem dados")
    if mapa:
        g = next((g for g in grades if g.linhas), grades[0])
        return aplicar_mapeamento(g.linhas, mapa)
    erros = []
    for g in grades:
        if not g.linhas:
            continue
        topo = set()
        for ln in g.linhas[:12]:
            topo.update(L._textos_linha(ln))
        try:
            lt = _ler_erp(g, topo)
        except (L.ErroLeitura, ErroAnalise) as exc:
            erros.append(f"aba '{g.aba}': {exc}")
            continue
        if lt is not None:
            return lt
    g = next(g for g in grades if g.linhas)
    if ext != ".csv" and ext != ".txt" and _eh_movimento(g.linhas):
        return _ler_movimento(conteudo)
    achado = _acha_extrato(g.linhas)
    if achado:
        lt = Leitura(tipo="EXTRATO")
        _extrato_de_linhas(g.linhas, achado[0], achado[1], lt)
        if lt.extrato:
            _periodo(lt.extrato, lt)
            return lt
    if erros:
        raise ErroAnalise("; ".join(erros))
    return Leitura(tipo="PRECISA_MAPEAR", previa=_previa(g.linhas))


def linhas_para_mapa(nome: str, conteudo: bytes) -> List[list]:
    grades = _grades(nome, conteudo)
    g = next((g for g in grades if g.linhas), None)
    if g is None:
        raise ErroAnalise("o arquivo não tem dados")
    return g.linhas
