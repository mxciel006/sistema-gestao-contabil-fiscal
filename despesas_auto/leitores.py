"""Leitura dos arquivos de origem e reconhecimento automático do tipo de cada um.

Tipos reconhecidos
------------------
BALANCETE    Balancete/Plano de contas do ERP (código reduzido, classificação, descrição)
LANCAMENTOS  Relatório "LANÇAMENTOS" do ERP (data, débito, crédito, valor, histórico)
ENTRADAS     Relatório "ACOMPANHAMENTO DE ENTRADAS" do ERP Escrita Fiscal
DESPESAS     Export de Contas a Pagar do ERP no layout Despesas (com ou sem DÉBITO/CRÉDITO) e
             planilhas De-Para validadas no mesmo padrão de colunas (ex.: *_Candidatos_*.xlsx)

O reconhecimento é feito pelo CONTEÚDO (cabeçalhos/títulos), nunca pelo nome do arquivo, e as
colunas são localizadas pelo nome do cabeçalho (faixas entre cabeçalhos), o que tolera células
mescladas e deslocamentos típicos dos relatórios do ERP.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import util

EXTENSOES_PLANILHA = {".xls", ".xlsx", ".xlsm", ".xlsb", ".ods"}
EXTENSOES_TEXTO = {".csv", ".txt"}


log = logging.getLogger("despesas_auto")


class ErroLeitura(Exception):
    """Falha prevista de leitura (mensagem amigável em português)."""


# ============================================================================================
# Estruturas
# ============================================================================================
@dataclass
class Grade:
    arquivo: Path
    aba: str
    linhas: List[List[Any]]
    encoding: str = ""


@dataclass
class CabecalhoERP:
    empresa: str = ""
    cnpj: str = ""
    periodo_ini: Optional[dt.date] = None
    periodo_fim: Optional[dt.date] = None

    @property
    def periodo_txt(self) -> str:
        if self.periodo_ini and self.periodo_fim:
            return f"{self.periodo_ini:%d/%m/%Y} a {self.periodo_fim:%d/%m/%Y}"
        return ""

    def cobre(self, data: Optional[dt.date]) -> bool:
        return bool(data and self.periodo_ini and self.periodo_fim and self.periodo_ini <= data <= self.periodo_fim)


@dataclass
class Conta:
    codigo: int
    classificacao: str
    descricao: str
    analitica: bool = True
    origem: str = "BALANCETE"


@dataclass
class Lancamento:
    data: dt.date
    debito: int
    credito: int
    valor: float
    historico: str
    usuario: str
    linha: int
    numero: str = ""                   # nº do lançamento no ERP (vem do Razão)


@dataclass
class NotaEntrada:
    data_emissao: Optional[dt.date]
    data_entrada: Optional[dt.date]
    nota: str
    serie: str
    especie: str
    fornecedor: str
    cnpj: str
    cfop: str
    acumulador: str
    uf: str
    valor_contabil: float
    impostos: List[Tuple[str, float, float, float]] = field(default_factory=list)  # tipo, base, aliq, valor
    linha: int = 0

    @property
    def retencoes(self) -> float:
        return round(sum(v for t, _b, _a, v in self.impostos
                         if t in {"IRRF", "CRF", "INSS-RET", "ISS RET.", "PIS RET", "COFINS RET", "CSLL RET"}), 2)


@dataclass
class ArquivoDespesas:
    arquivo: Path
    aba: str
    cabecalhos: List[str]              # texto original dos cabeçalhos
    chaves: List[str]                  # cabeçalho normalizado com ocorrência ("NATUREZA#2")
    linhas: List[List[Any]]            # valores originais, alinhados a `cabecalhos`
    linha_inicial: int                 # nº (1-based) da 1ª linha de dados no arquivo
    encoding: str = ""

    def idx(self, chave: str) -> Optional[int]:
        try:
            return self.chaves.index(chave)
        except ValueError:
            return None


@dataclass
class ArquivoIdentificado:
    caminho: Path
    tipo: str                          # BALANCETE | LANCAMENTOS | ENTRADAS | DESPESAS | IGNORADO
    motivo: str = ""
    cabecalho: CabecalhoERP = field(default_factory=CabecalhoERP)
    dados: Any = None
    encoding: str = ""
    totais: Dict[str, Any] = field(default_factory=dict)


# ============================================================================================
# Leitura física
# ============================================================================================
def ler_arquivo(caminho: Path) -> List[Grade]:
    caminho = Path(caminho)
    ext = caminho.suffix.lower()
    if ext in EXTENSOES_TEXTO:
        linhas, enc = util.ler_csv(caminho)
        return [Grade(caminho, caminho.stem, [list(l) for l in linhas], enc)]
    if ext not in EXTENSOES_PLANILHA:
        raise ErroLeitura(f"extensão '{ext}' não suportada")
    try:
        from python_calamine import CalamineWorkbook
    except ImportError as exc:  # pragma: no cover - dependência obrigatória
        raise ErroLeitura("biblioteca 'python-calamine' não instalada (veja requirements.txt)") from exc
    try:
        wb = CalamineWorkbook.from_path(str(caminho))
    except PermissionError as exc:
        raise ErroLeitura("arquivo bloqueado por outro programa (feche-o no Excel e tente novamente)") from exc
    except Exception as exc:
        cabeca = caminho.read_bytes()[:200].lstrip().lower()
        if cabeca.startswith(b"<"):
            raise ErroLeitura("o arquivo é um HTML salvo com extensão .xls - abra no Excel e use "
                              "'Salvar como' > Pasta de Trabalho do Excel (.xlsx)") from exc
        raise ErroLeitura(f"não foi possível abrir a planilha ({exc})") from exc
    grades = []
    for nome in wb.sheet_names:
        try:
            linhas = wb.get_sheet_by_name(nome).to_python(skip_empty_area=False)
        except Exception as exc:  # aba de gráfico ou protegida: ignora, mas deixa rastro no log técnico
            log.warning("Aba '%s' de %s não pôde ser lida e foi ignorada: %s", nome, caminho.name, exc)
            continue
        grades.append(Grade(caminho, nome, linhas))
    return grades


# ============================================================================================
# Auxiliares de varredura
# ============================================================================================
def _txt(v) -> str:
    return util.norm_txt(v) if isinstance(v, str) else ""


def _nao_vazio(v) -> bool:
    return v is not None and not (isinstance(v, str) and not v.strip())


def _s(v) -> str:
    """Texto de célula; números inteiros sem '.0' (CFOP, acumulador, espécie)."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _textos_linha(linha) -> List[str]:
    return [_txt(v) for v in linha if isinstance(v, str) and v.strip()]


def _acha_cabecalho(linhas, exigidos: List[str], limite: int = 40) -> Optional[int]:
    for i, ln in enumerate(linhas[:limite]):
        tx = set(_textos_linha(ln))
        if all(e in tx for e in exigidos):
            return i
    return None


def _faixas(linha_cab, nomes: Dict[str, str]) -> Dict[str, Tuple[int, int]]:
    """Mapeia campo -> (col_ini, col_fim_exclusivo) usando a posição dos cabeçalhos.

    `nomes`: campo -> texto normalizado do cabeçalho. Cabeçalhos repetidos usam sufixo '#n'.
    """
    posicoes = []  # (col, texto_norm_com_ocorrencia)
    vistos: Dict[str, int] = {}
    for c, v in enumerate(linha_cab):
        t = _txt(v)
        if not t:
            continue
        vistos[t] = vistos.get(t, 0) + 1
        posicoes.append((c, t if vistos[t] == 1 else f"{t}#{vistos[t]}"))
    faixas = {}
    for campo, alvo in nomes.items():
        for k, (c, t) in enumerate(posicoes):
            if t == alvo:
                fim = posicoes[k + 1][0] if k + 1 < len(posicoes) else len(linha_cab) + 5
                faixas[campo] = (c, fim)
                break
    return faixas


def _valor(linha, faixa: Optional[Tuple[int, int]]):
    if not faixa:
        return None
    ini, fim = faixa
    for c in range(ini, min(fim, len(linha))):
        if _nao_vazio(linha[c]):
            return linha[c]
    return None


def _datas_em(linha) -> List[dt.date]:
    out = []
    for v in linha:
        if isinstance(v, (dt.date, dt.datetime)):
            out.append(util.to_date(v))
        elif isinstance(v, str):
            out += [util.to_date(x) for x in re.findall(r"\d{2}/\d{2}/\d{4}", v)]
    return [d for d in out if d]


def ler_cabecalho_erp(linhas) -> CabecalhoERP:
    cab = CabecalhoERP()
    for i, ln in enumerate(linhas[:10]):
        cel = [(c, v) for c, v in enumerate(ln) if _nao_vazio(v)]
        for k, (c, v) in enumerate(cel):
            t = _txt(v)
            prox = cel[k + 1][1] if k + 1 < len(cel) else None
            if t in ("C N P J", "CNPJ") and prox is not None and not cab.cnpj:
                cab.cnpj = util.norm_documento(prox)[0]
            elif t == "EMPRESA" and prox is not None and not cab.empresa:
                cab.empresa = str(prox).strip()
            elif t == "PERIODO" and not cab.periodo_ini:
                ds = _datas_em(ln)
                if len(ds) >= 2:
                    cab.periodo_ini, cab.periodo_fim = ds[0], ds[1]
        if i == 0 and not cab.empresa and cel:
            cab.empresa = re.sub(r"^\d+\s*-\s*", "", str(cel[0][1])).strip()
    return cab


# ============================================================================================
# Parsers
# ============================================================================================
def parse_balancete(g: Grade) -> Tuple[Dict[int, Conta], Dict[str, Any]]:
    h = _acha_cabecalho(g.linhas, ["CODIGO", "CLASSIFICACAO"])
    if h is None:
        raise ErroLeitura("cabeçalho 'Código / Classificação' não encontrado no balancete")
    cab = g.linhas[h]
    desc_alvo = "DESCRICAO DA CONTA" if "DESCRICAO DA CONTA" in _textos_linha(cab) else "DESCRICAO"
    fx = _faixas(cab, {"codigo": "CODIGO", "classif": "CLASSIFICACAO", "desc": desc_alvo})
    contas: Dict[int, Conta] = {}
    for ln in g.linhas[h + 1:]:
        cod = util.codigo_conta(_valor(ln, fx.get("codigo")))
        cl = _valor(ln, fx.get("classif"))
        ds = _valor(ln, fx.get("desc"))
        if cod is None or not isinstance(cl, str) or not re.fullmatch(r"\d+(\.\d+)*", cl.strip()):
            continue
        contas[cod] = Conta(cod, cl.strip(), str(ds or "").strip(), True, "BALANCETE")
    classifs = [c.classificacao for c in contas.values()]
    prefixos = {c.rsplit(".", 1)[0] for c in classifs if "." in c}
    for c in contas.values():
        c.analitica = c.classificacao not in prefixos
    return contas, {"contas": len(contas), "analiticas": sum(c.analitica for c in contas.values())}


def parse_lancamentos(g: Grade) -> Tuple[List[Lancamento], Dict[str, Any]]:
    h = _acha_cabecalho(g.linhas, ["DATA", "DEBITO", "CREDITO", "VALOR", "HISTORICO"])
    if h is None:
        raise ErroLeitura("cabeçalho 'Data / Débito / Crédito / Valor / Histórico' não encontrado")
    fx = _faixas(g.linhas[h], {"data": "DATA", "deb": "DEBITO", "cred": "CREDITO", "valor": "VALOR",
                               "saldo": "DEBITO CREDITO", "hist": "HISTORICO", "usuario": "USUARIO"})
    out: List[Lancamento] = []
    totais: Dict[str, Any] = {}
    atual: Optional[Lancamento] = None
    ini_hist = fx["hist"][0]
    fim_hist = fx["usuario"][0] if "usuario" in fx else fx["hist"][1]
    for i, ln in enumerate(g.linhas[h + 1:], start=h + 2):
        textos = [str(v) for v in ln if isinstance(v, str) and v.strip()]
        if any(t.strip().startswith("Total de débitos") for t in textos):
            totais["total_debitos"] = next((util.to_float(v) for v in ln if isinstance(v, (int, float))), None)
            atual = None
            continue
        if any(t.strip().startswith("Total de créditos") for t in textos):
            totais["total_creditos"] = next((util.to_float(v) for v in ln if isinstance(v, (int, float))), None)
            continue
        if any(t.strip().startswith("Número de lançamentos") for t in textos):
            totais["qtd_lancamentos"] = next((int(v) for v in ln if isinstance(v, (int, float))), None)
            continue
        data = util.to_date(_valor(ln, fx["data"])) if isinstance(_valor(ln, fx["data"]), (dt.date, str)) else None
        valor = util.to_float(_valor(ln, fx["valor"]))
        if data and valor is not None:
            hist = " ".join(str(ln[c]).strip() for c in range(ini_hist, min(fim_hist, len(ln)))
                            if isinstance(ln[c], str) and ln[c].strip())
            atual = Lancamento(data, util.codigo_conta(_valor(ln, fx["deb"])) or 0,
                               util.codigo_conta(_valor(ln, fx["cred"])) or 0, round(valor, 2), hist,
                               str(_valor(ln, fx.get("usuario")) or ""), i)
            out.append(atual)
            continue
        # linha de continuação do histórico (somente texto na faixa de histórico)
        so_hist = [c for c, v in enumerate(ln) if _nao_vazio(v)]
        if atual and so_hist and all(ini_hist <= c < fim_hist for c in so_hist):
            atual.historico += " " + " ".join(str(ln[c]).strip() for c in so_hist)
    return out, totais


def parse_razao(g: Grade) -> Tuple[List[Lancamento], Dict[str, Any]]:
    """Relatório "RAZÃO" do ERP convertido no MESMO formato do relatório LANÇAMENTOS (autorizado em 23/11/2026).

    O razão lista cada lançamento dentro de cada conta: com contrapartida (Cta.C.Part.), o mesmo lançamento aparece
    nas duas contas e é contado uma vez (chave data + número + débito + crédito + valor). Sem contrapartida (partida
    múltipla), cada linha vira um lançamento de um lado só (débito OU crédito = 0), como no relatório Lançamentos;
    se o número tiver exatamente 1 débito e 1 crédito de mesmo valor, vira um lançamento completo.
    """
    h = _acha_cabecalho(g.linhas, ["DATA", "HISTORICO", "DEBITO", "CREDITO", "SALDO"])
    if h is None:
        raise ErroLeitura("cabeçalho 'Data / Histórico / Débito / Crédito / Saldo' do Razão não encontrado")
    fx = _faixas(g.linhas[h], {"data": "DATA", "num": "NUMERO", "hist": "HISTORICO", "cp": "CTA C PART",
                               "deb": "DEBITO", "cred": "CREDITO", "saldo": "SALDO"})
    for k in ("data", "num", "hist", "deb", "cred"):
        if k not in fx:
            raise ErroLeitura(f"coluna '{k}' do Razão não encontrada")
    # colunas exatas (o razão usa células mescladas; débito/crédito ficam na 1ª coluna da faixa)
    c_deb, c_cred = fx["deb"][0], fx["cred"][0]
    c_cp = fx["cp"][0] if "cp" in fx else None
    vistos = set()
    out: List[Lancamento] = []
    sem_cp: Dict[Tuple, List[Tuple[int, str, float, str, int]]] = {}
    conta = None
    linhas_mov = 0
    total_deb = total_cred = 0.0
    for i, ln in enumerate(g.linhas, start=1):
        if ln and isinstance(ln[0], str) and ln[0].strip().startswith("Conta:"):
            conta = next((util.codigo_conta(v) for v in ln[1:4] if isinstance(v, (int, float))), None)
            continue
        if conta is None or not ln:
            continue
        data = util.to_date(ln[0]) if isinstance(ln[0], (dt.date, dt.datetime)) else None
        if not data:
            continue
        deb = util.to_float(ln[c_deb]) if c_deb < len(ln) else None
        cred = util.to_float(ln[c_cred]) if c_cred < len(ln) else None
        valor, lado = (deb, "D") if deb else ((cred, "C") if cred else (None, ""))
        if not valor:
            continue
        linhas_mov += 1
        total_deb += deb or 0
        total_cred += cred or 0
        numero = _s(_valor(ln, fx["num"]))
        hist = " ".join(str(v).strip() for v in ln[fx["hist"][0]:fx["hist"][1]] if isinstance(v, str) and v.strip())
        cp = util.codigo_conta(ln[c_cp]) if c_cp is not None and c_cp < len(ln) else None
        if cp:
            d, c = (conta, cp) if lado == "D" else (cp, conta)
            chave = (data, numero, d, c, round(valor, 2))
            if chave in vistos:
                continue
            vistos.add(chave)
            out.append(Lancamento(data, d, c, round(valor, 2), hist, "", i, numero))
        else:
            sem_cp.setdefault((data, numero), []).append((conta, lado, round(valor, 2), hist, i))
    multiplas = 0
    for (data, numero), itens in sem_cp.items():
        debs = [x for x in itens if x[1] == "D"]
        creds = [x for x in itens if x[1] == "C"]
        soma_d, soma_c = round(sum(x[2] for x in debs), 2), round(sum(x[2] for x in creds), 2)
        if len(creds) == 1 and debs and abs(soma_d - soma_c) < 0.005:      # 1 crédito pagando N débitos
            for x in debs:
                out.append(Lancamento(data, x[0], creds[0][0], x[2], x[3], "", x[4], numero))
            continue
        if len(debs) == 1 and creds and abs(soma_d - soma_c) < 0.005:      # 1 débito contra N créditos
            for x in creds:
                out.append(Lancamento(data, debs[0][0], x[0], x[2], x[3], "", x[4], numero))
            continue
        multiplas += 1
        for conta_, lado, valor, hist, linha in itens:
            out.append(Lancamento(data, conta_ if lado == "D" else 0, conta_ if lado == "C" else 0, valor, hist, "",
                                  linha, numero))
    out.sort(key=lambda l: (l.data, l.linha))
    totais = {"origem": "RAZAO", "linhas_razao": linhas_mov, "partidas_multiplas": multiplas,
              "razao_debitos": round(total_deb, 2), "razao_creditos": round(total_cred, 2)}
    return out, totais


_IMPOSTOS_RET = {"IRRF", "CRF", "INSS-RET", "ISS RET.", "PIS RET", "COFINS RET", "CSLL RET"}


def parse_entradas(g: Grade) -> Tuple[List[NotaEntrada], Dict[str, Any]]:
    h = _acha_cabecalho(g.linhas, ["DATA EMISSAO", "NOTA", "FORNECEDOR", "VALOR CONTABIL"])
    if h is None:
        raise ErroLeitura("cabeçalho do Acompanhamento de Entradas não encontrado")
    fx = _faixas(g.linhas[h], {
        "emissao": "DATA EMISSAO", "entrada": "DATA ENTRADA", "nota": "NOTA", "serie": "SERIE",
        "especie": "ESPECIE", "fornecedor": "FORNECEDOR", "cnpj": "CNPJ CPF CEI CAEPF", "cfop": "CFOP",
        "ac": "AC", "uf": "UF", "vc": "VALOR CONTABIL", "tipo": "TIPO", "base": "BASE CALCULO",
        "aliq": "ALIQ", "valor": "VALOR"})
    notas: List[NotaEntrada] = []
    totais: Dict[str, Any] = {}
    atual: Optional[NotaEntrada] = None
    em_total = None
    for i, ln in enumerate(g.linhas[h + 1:], start=h + 2):
        textos = [_txt(v) for v in ln if isinstance(v, str)]
        if "TOTAL GERAL" in textos:
            em_total, atual = "geral", None
            continue
        if "TOTAL FORNECEDOR" in textos:
            em_total, atual = "fornecedor", None
            continue
        if "DATA EMISSAO" in textos or "ACOMPANHAMENTO DE ENTRADAS" in textos or "PAGINA" in textos:
            continue  # cabeçalho repetido de página
        emis = _valor(ln, fx["emissao"])
        nota = _valor(ln, fx["nota"])
        if isinstance(emis, (dt.date, dt.datetime)) and nota is not None:
            em_total = None
            doc = util.norm_documento(_valor(ln, fx.get("cnpj")))[0]
            atual = NotaEntrada(util.to_date(emis), util.to_date(_valor(ln, fx.get("entrada"))),
                                util.numero_nf(nota), _s(_valor(ln, fx.get("serie"))),
                                _s(_valor(ln, fx.get("especie"))), _s(_valor(ln, fx.get("fornecedor"))),
                                doc, _s(_valor(ln, fx.get("cfop"))), _s(_valor(ln, fx.get("ac"))), _s(_valor(ln, fx.get("uf"))),
                                round(util.to_float(_valor(ln, fx["vc"])) or 0.0, 2), [], i)
            notas.append(atual)
        tipo = _valor(ln, fx.get("tipo"))
        if isinstance(tipo, str) and tipo.strip():
            t = tipo.strip()
            if atual is not None and em_total is None:
                atual.impostos.append((t, util.to_float(_valor(ln, fx.get("base"))) or 0.0,
                                       util.to_float(_valor(ln, fx.get("aliq"))) or 0.0,
                                       util.to_float(_valor(ln, fx.get("valor"))) or 0.0))
            elif em_total == "geral":
                vc = util.to_float(_valor(ln, fx["vc"]))
                if vc is not None and "valor_contabil" not in totais:
                    totais["valor_contabil"] = round(vc, 2)
    return notas, totais


# --- Despesas (ERP) ------------------------------------------------------------------------
CAMPOS_DESPESAS = {
    "id": "ID", "numero": "NUMERO", "valor_parcela": "VALOR PARCELA", "valor_total": "VALOR TOTAL",
    "razao": "RAZAO SOCIAL FORNECEDOR", "debito": "DEBITO", "credito": "CREDITO", "emissao": "DATA EMISSAO",
    "valor_bruto": "VALOR BRUTO", "natureza": "NATUREZA", "tipo_titulo": "TIPO DO TITULO",
    "centro_custo": "CENTRO DE CUSTO", "valor_pago": "VALOR PAGO", "data_baixa": "DATA BAIXA",
    "data_debito": "DATA DEBITO", "observacao": "OBSERVACAO", "banco": "BANCO",
    "apelido": "FORNECEDOR APELIDO", "competencia": "COMPETENCIA", "cnpj": "CNPJ CPF FORNECEDOR",
    "nf": "NF", "cnpj_empresa": "CNPJ EMPRESA RECEBIMENTO NF", "conta_natureza": "CONTA CONTABIL DA NATUREZA",
}
# sinônimos de cabeçalho (layouts alternativos)
SINONIMOS = {"TIPO DE TITULO": "TIPO DO TITULO", "RECORRENTE PONTUAL": "RECORRENTE PONTUAL",
             "DEBITO CONTABIL": "DEBITO", "CREDITO CONTABIL": "CREDITO", "CONTA DEBITO": "DEBITO",
             "CONTA CREDITO": "CREDITO"}


def _chaves_cabecalho(cab: List[Any]) -> List[str]:
    vistos: Dict[str, int] = {}
    out = []
    for v in cab:
        t = SINONIMOS.get(util.norm_cabecalho(v), util.norm_cabecalho(v))
        if not t:
            out.append("")
            continue
        vistos[t] = vistos.get(t, 0) + 1
        out.append(t if vistos[t] == 1 else f"{t}#{vistos[t]}")
    return out


def parse_despesas(g: Grade) -> ArquivoDespesas:
    melhor, melhor_qtd = None, 0
    alvos = set(CAMPOS_DESPESAS.values())
    for i, ln in enumerate(g.linhas[:15]):
        qtd = len(alvos & set(_chaves_cabecalho(ln)))
        if qtd > melhor_qtd:
            melhor, melhor_qtd = i, qtd
    if melhor is None or melhor_qtd < 5:
        raise ErroLeitura("cabeçalho do layout Despesas não encontrado")
    cab = g.linhas[melhor]
    ncol = max((c + 1 for c, v in enumerate(cab) if _nao_vazio(v)), default=0)
    linhas = []
    for ln in g.linhas[melhor + 1:]:
        ln = list(ln[:ncol]) + [""] * max(0, ncol - len(ln))
        if any(_nao_vazio(v) for v in ln):
            linhas.append(ln)
    return ArquivoDespesas(g.arquivo, g.aba, [str(v) if v is not None else "" for v in cab[:ncol]],
                           _chaves_cabecalho(cab[:ncol]), linhas, melhor + 2, g.encoding)


# ============================================================================================
# Identificação
# ============================================================================================
def identificar(caminho: Path) -> List[ArquivoIdentificado]:
    """Lê o arquivo e devolve 1 item por aba relevante (ou 1 item IGNORADO com o motivo)."""
    caminho = Path(caminho)
    try:
        grades = ler_arquivo(caminho)
    except ErroLeitura as exc:
        return [ArquivoIdentificado(caminho, "IGNORADO", str(exc))]
    achados: List[ArquivoIdentificado] = []
    for g in grades:
        topo = set()
        for ln in g.linhas[:12]:
            topo.update(_textos_linha(ln))
        try:
            if "BALANCETE" in topo or "PLANO DE CONTAS" in topo:
                contas, tot = parse_balancete(g)
                if contas:
                    achados.append(ArquivoIdentificado(caminho, "BALANCETE", f"aba '{g.aba}'",
                                                       ler_cabecalho_erp(g.linhas), contas, g.encoding, tot))
                continue
            if "RAZAO" in topo and "LANCAMENTOS" not in topo:
                lancs, tot = parse_razao(g)
                if lancs:
                    achados.append(ArquivoIdentificado(caminho, "LANCAMENTOS", f"aba '{g.aba}' (Razão convertido)",
                                                       ler_cabecalho_erp(g.linhas), lancs, g.encoding, tot))
                continue
            if "LANCAMENTOS" in topo:
                lancs, tot = parse_lancamentos(g)
                achados.append(ArquivoIdentificado(caminho, "LANCAMENTOS", f"aba '{g.aba}'",
                                                   ler_cabecalho_erp(g.linhas), lancs, g.encoding, tot))
                continue
            if "ACOMPANHAMENTO DE ENTRADAS" in topo:
                notas, tot = parse_entradas(g)
                achados.append(ArquivoIdentificado(caminho, "ENTRADAS", f"aba '{g.aba}'",
                                                   ler_cabecalho_erp(g.linhas), notas, g.encoding, tot))
                continue
            chaves = set()
            for ln in g.linhas[:15]:
                chaves.update(_chaves_cabecalho(ln))
            if {"NATUREZA", "VALOR PARCELA"} <= chaves or {"CNPJ CPF FORNECEDOR", "DEBITO", "CREDITO"} <= chaves:
                desp = parse_despesas(g)
                if desp.linhas:
                    achados.append(ArquivoIdentificado(caminho, "DESPESAS", f"aba '{g.aba}'",
                                                       CabecalhoERP(), desp, g.encoding))
        except ErroLeitura as exc:
            achados.append(ArquivoIdentificado(caminho, "IGNORADO", f"aba '{g.aba}': {exc}"))
    if not achados:
        abas = ", ".join(f"'{g.aba}'" for g in grades) or "nenhuma aba com dados"
        achados.append(ArquivoIdentificado(caminho, "IGNORADO",
                                           f"layout não reconhecido ({abas}) - não é Despesas, Balancete, "
                                           "Lançamentos nem Acompanhamento de Entradas"))
    return achados
