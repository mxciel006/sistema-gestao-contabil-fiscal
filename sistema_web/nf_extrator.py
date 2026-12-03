"""Extração de dados de NFS-e e faturas (26/11/2026) para a tela NF de Serviços do Dep. Contábil.

Fontes, da mais confiável para a menos: XML da NFS-e (padrão nacional ou ABRASF) > texto do PDF (pypdf) > OCR
(pypdfium2 renderiza a página, Tesseract com o modelo 'por' lê). Os campos achados por regra genérica vêm com
marcas de "conferir": cada prefeitura/concessionária tem um modelo; CNPJ (com dígito verificador), datas e valores
são os mais confiáveis. Nada aqui executa conteúdo do arquivo.
"""
from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from despesas_auto import util

RAIZ = Path(__file__).resolve().parents[1]
TESSDATA = RAIZ / "ocr" / "tessdata"
TESSERACT_PADRAO = [Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
                    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")]
RETENCOES = ("iss", "irrf", "inss", "pis", "cofins", "csll")


@dataclass
class Extraido:
    origem: str = ""                       # XML | PDF | OCR | MANUAL
    fornecedor: str = ""
    documento: str = ""                    # CNPJ/CPF do prestador, só dígitos
    numero: str = ""
    emissao: Optional[dt.date] = None
    bruto: int = 0                         # centavos
    liquido: int = 0
    bruto_do_liquido: bool = False         # bruto não achado no documento: usado o valor líquido (conferir)
    retencoes: Dict[str, int] = field(default_factory=lambda: {k: 0 for k in RETENCOES})
    descricao: str = ""
    conferir: List[str] = field(default_factory=list)     # campos achados com pouca confiança
    texto: str = ""                        # texto lido (para conferência)


# ------------------------------------------------------------------------------------------------ utilidades
def valor_centavos(txt: str) -> Optional[int]:
    """'7.357,67' / '7536.67' / '62,4' / '1.200' -> centavos."""
    s = re.sub(r"[^\d.,]", "", txt or "")
    if not s or not re.search(r"\d", s):
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif s.count(".") > 1 or re.search(r"\.\d{3}$", s):
        s = s.replace(".", "")
    try:
        return int(round(float(s) * 100))
    except ValueError:
        return None


def data_br(txt: str) -> Optional[dt.date]:
    m = re.search(r"(\d{2})[/.](\d{2})[/.](\d{4})", txt or "")
    if not m:
        return None
    try:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


_CNPJ = re.compile(r"(?<!\d)(\d{2})[.,\s]?(\d{3})[.,\s]?(\d{3})\s?[/|]?\s?(\d{4})\s?[-.]?\s?(\d{2})(?!\d)")
_CPF = re.compile(r"(?<!\d)(\d{3})\.(\d{3})\.(\d{3})-(\d{2})(?!\d)")


_CONFUSOES = {"0": "86", "1": "7", "3": "8", "5": "6", "6": "58", "7": "1", "8": "063"}   # trocas típicas de OCR


def reparar_cnpj(d: str) -> str:
    """OCR: se trocando UM dígito por um parecido o CNPJ fica válido (e só há uma troca possível), usa essa."""
    opcoes = set()
    for i, c in enumerate(d):
        for n in _CONFUSOES.get(c, ""):
            t = d[:i] + n + d[i + 1:]
            if util._dv_cnpj_ok(t):
                opcoes.add(t)
    return opcoes.pop() if len(opcoes) == 1 else ""


def documentos(texto: str, ocr: bool = False) -> List[str]:
    """CNPJs (e CPFs formatados) válidos pelo dígito verificador, na ordem em que aparecem."""
    achados = []
    for m in _CNPJ.finditer(texto):
        d = "".join(m.groups())
        if not util._dv_cnpj_ok(d):
            d = reparar_cnpj(d) if ocr and re.search(r"CNPJ", texto[max(0, m.start() - 40):m.start()], re.I) else ""
        if d and d not in achados:
            achados.append(d)
    for m in _CPF.finditer(texto):
        d = "".join(m.groups())
        if util._dv_cpf_ok(d) and d not in achados:
            achados.append(d)
    return achados


def _primeiro(padroes, texto, flags=re.I | re.S):
    for p in padroes:
        m = re.search(p, texto, flags)
        if m:
            return m
    return None


_SUFIXO = re.compile(r"\b(LTDA|S\.?\s?A\.?|S/A|EIRELI|ME|EPP|MEI|CIA|COMPANHIA|COOPERATIVA|ASSOCIA[ÇC][ÃA]O|"
                     r"SOCIEDADE|DISTRIBUI[ÇC][ÃA]O|BRASIL)\b\.?", re.I)
_ROTULO = re.compile(r"^(CPF|CNPJ|NIF|Inscri|Telefone|Endere|E-?mail|Munic|CEP|Nome|Raz[ãa]o|Insc\.|Data|N[úu]mero|"
                     r"C[óo]digo|Valor|RPS|Prestador|Tomador|Chave|A autenticidade)", re.I)


def _limpa_nome(l: str) -> str:
    l = _CNPJ.sub(" ", l)
    l = re.sub(r"(CNPJ|CPF)\s*(Matriz|Filial)?\s*[:\-–“\"]*", " ", l, flags=re.I)
    l = re.sub(r"Insc\.?\s*Estadual.*|INSC\. ESTADUAL.*|Inscri[çc][ãa]o.*", "", l, flags=re.I)
    l = re.sub(r"^[\s/\-|:.,()“\"]+|[\s/\-|:,“\"]+$", "", l)
    l = re.sub(r"(\s+[\d][\d/\-.]*)+$", "", l)          # agência/conta/telefone colados no fim (boletos)
    return re.sub(r"\s{2,}", " ", l).strip()


def _nome_perto(texto: str, doc: str, empresa_nome: str = "") -> str:
    """Razão social do prestador: rótulo explícito ou, perto de cada ocorrência do CNPJ, a linha que mais parece
    nome de empresa (sufixo LTDA/S.A./ME..., maiúsculas, proximidade), nunca o nome do tomador."""
    m = re.search(r"Nome\s*/\s*Nome Empresarial\s*\n([^\n]{3,120})", texto)
    if m and not _ROTULO.match(m.group(1)):
        return _limpa_nome(m.group(1))
    linhas = [l.strip() for l in texto.splitlines()]
    formatado = re.compile(r"\D?".join(re.escape(c) for c in doc))
    ocorr = [i for i, l in enumerate(linhas) if formatado.search(l) and _CNPJ.search(l)] or \
        [i for i, l in enumerate(linhas) if doc in re.sub(r"\D", "", l)] or \
        [i for i, l in enumerate(linhas) for m in _CNPJ.finditer(l) if reparar_cnpj("".join(m.groups())) == doc]
    melhor, nota_melhor = "", -99.0
    for alvo in ocorr:
        for j in range(max(0, alvo - 5), min(len(linhas), alvo + 6)):
            bruto = linhas[j]
            if j != alvo and _ROTULO.match(bruto):
                continue
            c = _limpa_nome(bruto)
            letras = re.sub(r"[^A-Za-zÀ-ú]", "", c)
            if len(letras) < 5 or re.match(r"^\d", c) or re.search(r"@|www\.|http|R\$|\d{2}/\d{2}/\d{4}", c, re.I):
                continue
            if empresa_nome and util.similaridade_razao(c, empresa_nome) >= 0.6:
                continue
            nota = (4 if _SUFIXO.search(c) else 0) + (1 if letras.isupper() else 0) - 0.4 * abs(j - alvo) + \
                (0.5 if j == alvo else 0)
            if nota > nota_melhor:
                melhor, nota_melhor = c, nota
    return melhor[:120]


def _descricao_fatura(texto: str) -> str:
    t = util.norm_txt(texto)
    for chave, desc in (("ENERGIA ELETRICA", "Energia elétrica"), ("TELEFONICA", "Telefonia"), ("VIVO", "Telefonia"),
                        ("CLARO", "Telefonia"), ("INTERNET", "Internet"), ("LOCACAO DE BENS", "Locação de bens móveis"),
                        ("LOCACAO", "Locação"), ("ALUGUEL", "Aluguel"), ("AGUA", "Água e esgoto"),
                        ("HONORARIOS", "Honorários")):
        if chave in t:
            return desc
    return ""


# ------------------------------------------------------------------------------------------------ texto (PDF/OCR)
_DINHEIRO = r"(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2}|\d+\.\d{2}(?!\d))"


_ROTULOS_BRUTO = (
    r"VALOR TOTAL DO SERVI[ÇC]O\s*=?\s*R?\$?\s*" + _DINHEIRO,
    r"Valor do Servi[çc]o\s*\n?\s*R\$\s*" + _DINHEIRO,
    r"Valor dos Servi[çc]os\s*[:\n]?\s*R?\$?\s*" + _DINHEIRO,
    r"Total a Pagar[^\n]{0,15}\n?[^\n]{0,60}?R\$\s*" + _DINHEIRO,
    r"Total a Pagar[^\d\n]{0,20}\n?\s*" + _DINHEIRO,
    r"VALOR TOTAL\s*\n\s*" + _DINHEIRO,
    # NFS-e nacional (leiaute com IBS/CBS, 2026): "VALOR TOTAL DA NFS-e VALOR DA OPERAÇÃO / SERVIÇO" + "R$ x"
    r"VALOR DA OPERA[ÇC][ÃA]O\s*/\s*SERVI[ÇC]O\s*\n?\s*R?\$?\s*" + _DINHEIRO,
    r"VALOR TOTAL DA NFS-?e[^\n]*\n\s*R?\$?\s*" + _DINHEIRO,
    r"VALOR TOTAL DA NOTA\s*-?\s*R\$\s*" + _DINHEIRO,
)


def bruto_pelo_liquido(e: "Extraido") -> None:
    """Sem valor bruto no documento: usa o líquido e marca para conferência (regra pedida em 27/11/2026)."""
    if not e.bruto and e.liquido:
        e.bruto, e.bruto_do_liquido = e.liquido, True
        e.conferir = [c for c in e.conferir if c != "valor"] + ["valor bruto = líquido"]


def extrair_texto(texto: str, nome_arquivo: str = "", empresa: str = "", empresa_nome: str = "",
                  ocr: bool = False) -> Extraido:
    """Regras genéricas sobre o texto do documento. 'empresa' = CNPJ do tomador (para não confundir)."""
    texto = re.sub(r"[ \t]+\n", "\n", re.sub(r"\n\s*\n+", "\n", texto or ""))     # OCR: sem linhas em branco
    e = Extraido(texto=texto)
    docs = [d for d in documentos(texto, ocr) if d != empresa and d[:8] != (empresa or "x")[:8]]
    if docs:
        e.documento = docs[0]
        if len(set(d[:8] for d in docs)) > 1:
            e.conferir.append("documento")
    else:
        e.conferir.append("documento")
    e.fornecedor = _nome_perto(texto, e.documento, empresa_nome) if e.documento else ""
    if not e.fornecedor:
        e.conferir.append("fornecedor")
    # número
    m = _primeiro([r"N[úu]mero da NFS-?e\s*[:\n]\s*(\d{1,15})", r"NOTA FISCAL N[ºo°]\s*(\d{3,15})",
                   r"Fat(?:ura)?\.?\s*N[ºo°]\s*(\d{2,15})", r"N[úu]mero da Nota[\s\S]{0,200}?\n(\d{6,15})\n",
                   r"N[ºo°]\s*da\s*Conta:?\s*(\d{4,15})"], texto)
    if m:
        e.numero = m.group(1).lstrip("0") or "0"
    else:
        mf = re.search(r"(?:NFS?E?|NS|NF|FAT)\s*[-_]?\s*(\d{2,15})", nome_arquivo, re.I)
        if mf:
            e.numero = mf.group(1).lstrip("0") or "0"
        e.conferir.append("numero")
    # emissão (competência = mês da emissão)
    m = _primeiro([r"Data (?:e Hora )?(?:da |de )?emiss[ãa]o(?: da NFS-?e)?\s*[:\n]?\s*(\d{2}/\d{2}/\d{4})",
                   r"Emiss[ãa]o\s*:\s*(\d{2}/\d{2}/\d{4})", r"(\d{2}/\d{2}/\d{4})\s+\d{2}:\d{2}:\d{2}"], texto)
    e.emissao = data_br(m.group(1)) if m else None
    if e.emissao is None:
        datas = [data_br(x) for x in re.findall(r"\d{2}/\d{2}/\d{4}", texto)]
        datas = [d for d in datas if d]
        e.emissao = datas[0] if datas else None
        e.conferir.append("emissao")
    # valores: o 1º rótulo com valor diferente de zero (faturas de benefício trazem "Valor do serviço R$ 0,00")
    e.bruto = 0
    for padrao in _ROTULOS_BRUTO:
        for m in re.finditer(padrao, texto, re.I | re.M):
            e.bruto = valor_centavos(m.group(1)) or 0
            if e.bruto:
                break
        if e.bruto:
            break
    if not e.bruto:
        e.conferir.append("valor")
    m = _primeiro([r"Valor L[íi]quido(?: da NFS-?e)?\s*[:\n]?\s*R?\$?\s*([\d.,]+)"], texto)
    e.liquido = (valor_centavos(m.group(1)) or 0) if m else e.bruto
    # retenções rotuladas
    m = re.search(r"INSS \(R\$\)\s*IRRF \(R\$\)\s*CSLL \(R\$\)\s*COFINS \(R\$\)\s*PIS/PASEP \(R\$\)[^\n]*\n([^\n]+)", texto)
    if m:   # São Paulo
        vals = [valor_centavos(v) or 0 for v in re.findall(r"[\d.]+,\d{2}", m.group(1))]
        for k, v in zip(("inss", "irrf", "csll", "cofins", "pis"), vals):
            e.retencoes[k] = v
    for rot, chave in ((r"ISSQN Retido|ISS Retido|Valor do ISS Retido", "iss"),):
        m = re.search(rf"(?:{rot})\s*[:\n]?\s*R?\$?\s*([\d.]+,\d{{2}})", texto, re.I)
        if m:
            e.retencoes[chave] = valor_centavos(m.group(1)) or 0
    m = re.search(r"IRRF, ?CP, ?CSLL ?- ?Retidos\s*\n\s*R?\$?\s*([\d.]+,\d{2})", texto)
    if m and valor_centavos(m.group(1)) and not any(e.retencoes[k] for k in ("irrf", "inss", "csll")):
        e.retencoes["irrf"] = valor_centavos(m.group(1))       # nacional: soma; conferir a divisão
        e.conferir.append("retencoes")
    soma = sum(e.retencoes.values())
    if e.bruto and e.liquido and e.liquido < e.bruto and soma != e.bruto - e.liquido:
        e.conferir.append("retencoes")
    # descrição
    m = _primeiro([r"DISCRIMINA[ÇC][ÃA]O D[OE]S? SERVI[ÇC]OS?\s*\n(.{3,300}?)(?:\n[A-ZÇÃÕÉ ]{8,}\n|VALOR TOTAL|$)",
                   r"Descri[çc][ãa]o do Servi[çc]o\s*\n(.{3,300}?)(?:\n[A-ZÇÃÕÉ ]{8,}\n|$)",
                   r"\n(\d{3} - [^\n]{5,120})"], texto)
    e.descricao = re.sub(r"\s+", " ", m.group(1)).strip()[:150] if m else _descricao_fatura(texto)
    return e


# ------------------------------------------------------------------------------------------------ XML NFS-e
def _seguro(conteudo: bytes) -> bytes:
    cab = conteudo[:4096].upper()
    if b"<!DOCTYPE" in cab or b"<!ENTITY" in conteudo.upper():
        raise ValueError("XML com DOCTYPE/ENTITY não é aceito")
    return conteudo


def extrair_xml(conteudo: bytes, empresa: str = "") -> Extraido:
    """NFS-e padrão nacional (infNFSe/emit/valores) ou ABRASF (InfNfse/PrestadorServico/Valores). Por nome de tag,
    sem depender do namespace."""
    raiz = ET.fromstring(_seguro(conteudo))
    tags: Dict[str, List[ET.Element]] = {}
    for el in raiz.iter():
        tags.setdefault(el.tag.rsplit("}", 1)[-1].lower(), []).append(el)

    def txt(*nomes, dentro=None):
        for n in nomes:
            base = tags.get(n.lower(), []) if dentro is None else \
                [x for d in tags.get(dentro.lower(), []) for x in d.iter() if x.tag.rsplit("}", 1)[-1].lower() == n.lower()]
            for el in base:
                if el.text and el.text.strip():
                    return el.text.strip()
        return ""

    e = Extraido(origem="XML", texto=conteudo.decode("utf-8", errors="replace")[:20000])
    doc = util.so_digitos(txt("CNPJ", "CPF", dentro="emit") or txt("Cnpj", "Cpf", dentro="PrestadorServico")
                          or txt("Cnpj", "Cpf", dentro="IdentificacaoPrestador") or txt("Cnpj", dentro="Prestador"))
    e.documento = doc if doc != empresa else ""
    e.fornecedor = txt("xNome", dentro="emit") or txt("RazaoSocial", dentro="PrestadorServico") or txt("RazaoSocial")
    e.numero = (txt("nNFSe") or txt("Numero", dentro="InfNfse") or txt("Numero")).lstrip("0")
    e.emissao = None
    d = txt("dhEmi", "DataEmissao", "dCompet", "Competencia")
    if d:
        try:
            e.emissao = dt.date.fromisoformat(d[:10])
        except ValueError:
            e.emissao = data_br(d)
    e.bruto = valor_centavos(txt("vServ", "ValorServicos").replace(".", ",")) or 0
    liq = txt("vLiq", "ValorLiquidoNfse")
    e.liquido = valor_centavos(liq.replace(".", ",")) if liq else e.bruto
    def cent(v):
        return valor_centavos(v.replace(".", ",")) or 0 if v else 0
    nacional = bool(tags.get("infnfse") and tags.get("emit"))
    # federais: padrão nacional traz as retenções em vRetIRRF/vRetCP/vRetCSLL; ABRASF em ValorIr/ValorInss/...
    for k, nomes in {"irrf": ("vRetIRRF", "ValorIr"), "inss": ("vRetCP", "ValorInss"),
                     "csll": ("vRetCSLL", "ValorCsll")}.items():
        e.retencoes[k] = cent(txt(*nomes))
    if nacional:   # PIS/COFINS no nacional só são retidos conforme tpRetPisCofins: confere sempre que houver valor
        if cent(txt("vPis")) or cent(txt("vCofins")):
            e.conferir.append("retencoes")
    else:
        e.retencoes["pis"], e.retencoes["cofins"] = cent(txt("ValorPis")), cent(txt("ValorCofins"))
    # ISS retido: nacional tpRetISSQN 2/3 = retido (tomador/intermediário); ABRASF IssRetido 1 = sim
    tp, ab = txt("tpRetISSQN"), txt("IssRetido")
    if tp in ("2", "3") or (not tp and ab == "1"):
        e.retencoes["iss"] = cent(txt("vISSQN", "ValorIssRetido", "ValorIss"))
    e.descricao = re.sub(r"\s+", " ", txt("xDescServ", "Discriminacao"))[:150]
    for campo, ok in (("documento", e.documento), ("fornecedor", e.fornecedor), ("numero", e.numero),
                      ("emissao", e.emissao), ("valor", e.bruto)):
        if not ok:
            e.conferir.append(campo)
    return e


# ------------------------------------------------------------------------------------------------ PDF / OCR
def tesseract() -> Optional[Path]:
    achado = shutil.which("tesseract")
    if achado:
        return Path(achado)
    return next((p for p in TESSERACT_PADRAO if p.exists()), None)


def texto_pdf(caminho: Path) -> str:
    import pypdf
    r = pypdf.PdfReader(str(caminho))
    return "\n".join((pg.extract_text() or "") for pg in r.pages[:10])


def ocr_pdf(caminho: Path, max_paginas: int = 4) -> str:
    exe = tesseract()
    if exe is None or not (TESSDATA / "por.traineddata").exists():
        raise RuntimeError("OCR não instalado neste servidor (Tesseract + ocr/tessdata/por.traineddata)")
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(caminho))
    textos = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(min(len(doc), max_paginas)):
                arq = Path(tmp) / f"p{i}.png"
                doc[i].render(scale=300 / 72).to_pil().save(arq)
                r = subprocess.run([str(exe), str(arq), "stdout", "-l", "por", "--tessdata-dir", str(TESSDATA),
                                    "--psm", "4"], capture_output=True, timeout=120,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                textos.append(r.stdout.decode("utf-8", errors="replace"))
    finally:
        doc.close()
    return "\n".join(textos)


def extrair_arquivo(caminho: Path, empresa: str = "", empresa_nome: str = "") -> Extraido:
    """PDF (texto ou OCR) ou XML."""
    caminho = Path(caminho)
    if caminho.suffix.lower() == ".xml":
        e = extrair_xml(caminho.read_bytes(), empresa)
        bruto_pelo_liquido(e)
        return e
    texto = texto_pdf(caminho)
    origem = "PDF"
    if len(re.sub(r"\s", "", texto)) < 80:          # PDF escaneado (imagem)
        texto = ocr_pdf(caminho)
        origem = "OCR"
    e = extrair_texto(texto, caminho.name, empresa, empresa_nome, ocr=origem == "OCR")
    e.origem = origem
    bruto_pelo_liquido(e)
    return e
