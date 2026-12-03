"""Funções utilitárias: normalização de textos, documentos fiscais, valores, datas e CSV."""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

ENCODINGS = ("utf-8-sig", "cp1252", "latin-1")
TOLERANCIA_ARREDONDAMENTO = 0.02  # R$ - diferenças até este valor são tratadas como arredondamento

# Palavras sem valor de identificação em razões sociais
_STOP_RAZAO = {
    "LTDA", "ME", "EPP", "EIRELI", "SA", "S", "A", "SS", "CIA", "COMPANHIA", "DE", "DA", "DO", "DAS",
    "DOS", "E", "EM", "PARA", "COM", "THE", "INC", "LLC", "GMBH", "MEI", "SOCIEDADE", "LIMITADA",
}
_STOP_NATUREZA = {"DE", "DA", "DO", "DAS", "DOS", "E", "EM", "COM", "PARA", "A", "O", "AS", "OS"}


# --------------------------------------------------------------------------------------------
# Texto
# --------------------------------------------------------------------------------------------
def sem_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c))


def norm_txt(valor) -> str:
    """Maiúsculas, sem acentos, só letras/dígitos separados por espaço simples."""
    if valor is None:
        return ""
    s = sem_acentos(str(valor)).upper()
    s = re.sub(r"[^A-Z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_cabecalho(valor) -> str:
    return norm_txt(valor)


def tokens(texto: str, stop: Iterable[str] = ()) -> List[str]:
    stop = set(stop)
    return [t for t in norm_txt(texto).split() if t not in stop]


def nucleo_razao(nome) -> str:
    """Núcleo identificador de uma razão social.

    Remove prefixo de CNPJ de MEI ("35.496.222 FULANO"), CPF/CNPJ no final, sufixos societários
    e conectivos. Ex.: "12.345.678 FULANO DE TAL SILVA" -> "FULANO DE TAL SILVA".
    """
    if not nome:
        return ""
    s = str(nome)
    s = re.sub(r"\d[\d.\-/]{6,}\d", " ", s)  # documentos (CNPJ/CPF parciais ou completos)
    return " ".join(t for t in tokens(s) if t not in _STOP_RAZAO and not t.isdigit())


def similaridade_razao(a, b) -> float:
    """0..1 - semelhança entre duas razões sociais (núcleo)."""
    na, nb = nucleo_razao(a), nucleo_razao(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ta, tb = na.split(), nb.split()
    sa, sb = set(ta), set(tb)
    ratio = SequenceMatcher(None, na, nb).ratio()
    # Contenção: todos os tokens do nome menor presentes no maior (ex.: conta "FULANO - NOME FANTASIA")
    menor, maior = (sa, sb) if len(sa) <= len(sb) else (sb, sa)
    if len(menor) >= 2 and menor <= maior:
        # nomes começando igual recebem nota maior
        inicio = ta[: len(menor)] == tb[: len(menor)] or tb[: len(menor)] == ta[: len(menor)]
        return max(ratio, 0.96 if inicio else 0.93)
    if len(menor) == 1 and ta[0] == tb[0] and len(ta[0]) >= 6:
        return max(ratio, 0.90)  # nome de um só termo marcante (ex.: "TELEGUARDIAN") - exige revisão
    jacc = len(sa & sb) / len(sa | sb)
    return max(ratio * 0.95, jacc * 0.9)


def similaridade_descricao(a, b) -> float:
    """Semelhança entre descrição de natureza do ERP e descrição de conta contábil."""
    ta, tb = tokens(a, _STOP_NATUREZA), tokens(b, _STOP_NATUREZA)
    if not ta or not tb:
        return 0.0
    na, nb = " ".join(ta), " ".join(tb)
    if na == nb:
        return 1.0
    # tolera plural simples (SERVICO/SERVICOS)
    raiz = lambda t: t[:-1] if len(t) > 4 and t.endswith("S") else t  # noqa: E731
    sa, sb = {raiz(t) for t in ta}, {raiz(t) for t in tb}
    jacc = len(sa & sb) / len(sa | sb)
    ratio = SequenceMatcher(None, na, nb).ratio()
    return max(jacc, ratio * 0.95)


# --------------------------------------------------------------------------------------------
# Documentos fiscais
# --------------------------------------------------------------------------------------------
def so_digitos(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, float):
        if valor != valor:  # NaN
            return ""
        valor = f"{valor:.0f}"
    return re.sub(r"\D", "", str(valor))


def _dv_cnpj_ok(c: str) -> bool:
    if len(c) != 14 or c == c[0] * 14:
        return False
    def dv(base: str, pesos: Sequence[int]) -> str:
        s = sum(int(x) * p for x, p in zip(base, pesos)) % 11
        return "0" if s < 2 else str(11 - s)
    p1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    p2 = [6] + p1
    return c[12] == dv(c[:12], p1) and c[13] == dv(c[:13], p2)


def _dv_cpf_ok(c: str) -> bool:
    if len(c) != 11 or c == c[0] * 11:
        return False
    for i in (9, 10):
        s = sum(int(c[j]) * ((i + 1) - j) for j in range(i)) % 11
        if c[i] != ("0" if s < 2 else str(11 - s)):
            return False
    return True


def norm_documento(valor) -> Tuple[str, str, str]:
    """Normaliza CNPJ/CPF preservando zeros à esquerda.

    Retorna (documento, tipo['CNPJ'|'CPF'|''], alerta). Valores que chegaram como número
    (zeros perdidos pelo Excel) são recompostos e sinalizados.
    """
    if valor is None or (isinstance(valor, str) and not valor.strip()):
        return "", "", ""
    numerico = isinstance(valor, (int, float))
    d = so_digitos(valor)
    if not d:
        return "", "", ""
    alerta = ""
    if len(d) == 14:
        tipo = "CNPJ"
    elif len(d) in (12, 13):
        d, tipo = d.zfill(14), "CNPJ"
        alerta = "documento recomposto com zeros à esquerda"
    elif len(d) == 11:
        tipo = "CNPJ" if (not _dv_cpf_ok(d) and _dv_cnpj_ok(d.zfill(14))) else "CPF"
        if tipo == "CNPJ":
            d = d.zfill(14)
            alerta = "documento recomposto com zeros à esquerda"
    elif len(d) < 11:
        if _dv_cpf_ok(d.zfill(11)):
            d, tipo = d.zfill(11), "CPF"
        else:
            d, tipo = d.zfill(14), "CNPJ"
        alerta = "documento recomposto com zeros à esquerda"
    else:
        return d, "", "documento com quantidade de dígitos inválida"
    if numerico and not alerta:
        alerta = "documento recebido como número (verifique a formatação da origem)"
    ok = _dv_cnpj_ok(d) if tipo == "CNPJ" else _dv_cpf_ok(d)
    if not ok:
        alerta = (alerta + "; " if alerta else "") + f"{tipo} com dígito verificador inválido"
    return d, tipo, alerta


def formata_cnpj(c: str) -> str:
    if len(c) == 14:
        return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}"
    if len(c) == 11:
        return f"{c[:3]}.{c[3:6]}.{c[6:9]}-{c[9:]}"
    return c


def numero_nf(valor) -> str:
    """Número principal do documento ("14/E"->"14", "NS 08781070"->"8781070", "FAT 7731"->"7731")."""
    if valor is None:
        return ""
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    m = re.search(r"\d+", str(valor))
    if not m:
        return ""
    n = m.group(0).lstrip("0")
    return n or "0"


def codigo_conta(valor) -> Optional[int]:
    """Código reduzido de conta (inteiro) a partir de célula numérica ou texto."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, (int, float)):
        if isinstance(valor, float) and valor != valor:
            return None
        return int(valor) if float(valor).is_integer() and valor > 0 else None
    m = re.fullmatch(r"\s*(\d+)(?:[.,]0+)?\s*", str(valor))
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


# --------------------------------------------------------------------------------------------
# Valores e datas
# --------------------------------------------------------------------------------------------
def to_float(valor) -> Optional[float]:
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    s = str(valor).strip().replace("R$", "").replace(" ", "")
    if not s:
        return None
    neg = s.startswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-()")
    if "," in s:  # padrão brasileiro 1.234,56
        s = s.replace(".", "").replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


def to_date(valor) -> Optional[dt.date]:
    """Converte para data sem inverter dia/mês (padrão brasileiro dd/mm/aaaa)."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, dt.datetime):
        return valor.date()
    if isinstance(valor, dt.date):
        return valor
    if isinstance(valor, (int, float)):
        if 20000 < float(valor) < 80000:  # número serial do Excel
            return (dt.datetime(1899, 12, 30) + dt.timedelta(days=float(valor))).date()
        return None
    s = str(valor).strip()
    for fmt in ("%d/%m/%Y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S",
                "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def competencia(data: Optional[dt.date]) -> str:
    return f"{data.month:02d}/{data.year}" if data else ""


def comp_para_pasta(comp: str) -> str:
    """'09/2026' -> '2026-09'"""
    m, a = comp.split("/")
    return f"{a}-{m}"


def iguais(a: Optional[float], b: Optional[float], tol: float = 0.005) -> bool:
    return a is not None and b is not None and abs(a - b) <= tol


# --------------------------------------------------------------------------------------------
# CSV com fallback de encoding
# --------------------------------------------------------------------------------------------
def ler_texto(caminho: Path) -> Tuple[str, str]:
    dados = Path(caminho).read_bytes()
    for enc in ENCODINGS:
        try:
            return dados.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return dados.decode("latin-1", errors="replace"), "latin-1"


def ler_csv(caminho: Path) -> Tuple[List[List[str]], str]:
    texto, enc = ler_texto(caminho)
    amostra = texto[:5000]
    try:
        dialeto = csv.Sniffer().sniff(amostra, delimiters=";,\t|")
        sep = dialeto.delimiter
    except csv.Error:
        sep = ";" if amostra.count(";") >= amostra.count(",") else ","
    linhas = list(csv.reader(io.StringIO(texto), delimiter=sep))
    return linhas, enc


def gravar_csv(caminho: Path, cabecalho: Sequence[str], linhas: Iterable[Sequence]) -> None:
    """Grava CSV em utf-8-sig com ';' (abre corretamente no Excel em português)."""
    caminho = Path(caminho)
    caminho.parent.mkdir(parents=True, exist_ok=True)
    tmp = caminho.with_suffix(caminho.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(cabecalho)
        for ln in linhas:
            w.writerow(["" if v is None else v for v in ln])
    tmp.replace(caminho)


def agora_txt() -> str:
    return dt.datetime.now().strftime("%d/%m/%Y %H:%M:%S")
