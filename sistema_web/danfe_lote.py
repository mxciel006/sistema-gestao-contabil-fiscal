"""DANFE em lote: XML de NF-e/NFC-e -> PDF, gerado na hora (Fiscal > Cálculos, aba "DANFE em lote").

Decisões do usuário (03/12/2026): só Fiscal e Admin; NADA é gravado (os arquivos vivem só na requisição, como no
Confronto de NF-e); a tela oferece ZIP com um PDF por nota ou PDF único; não há PDFs prontos para reaproveitar.

Geração pela biblioteca BrazilFiscalReport (LGPL-3.0, Python puro sobre fpdf2): DANFE no leiaute MOC 7.0 ou
NT 2026.010 escolhido pela data de emissão (dhEmi) e DANFCe para NFC-e (modelo 65). O XML é conferido aqui antes
(sem DOCTYPE/ENTITY, sem bytes nulos), porque a biblioteca o lê com xml.etree sem proteção própria.

Conferido na própria biblioteca (03/12/2026): sem protocolo de autorização ou em homologação ela põe "SEM VALOR
FISCAL"; a marca "CANCELADA" só sai quando pedida (aqui: quando o XML do evento de cancelamento vem no mesmo lote);
a mensagem de contingência NÃO é impressa (tpEmis <> 1 vira aviso, sem alterar o PDF).
"""
from __future__ import annotations

import datetime as dt
import io
import logging
import re
import threading
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

MAX_TOTAL = 30 * 1024 * 1024          # soma do que é enviado (XMLs e .zip)
MAX_ENVIADOS = 300                    # arquivos escolhidos na tela
MAX_XML = 2 * 1024 * 1024             # cada XML
MAX_NOTAS = 300                       # notas por lote (a geração leva ~0,2 s por nota pequena)
MAX_ITENS = 5000                      # itens somados no lote (~25 ms por item; 5.000 itens ~ 2 min)
MAX_ZIP_EXPANDIDO = 60 * 1024 * 1024  # conteúdo descompactado de cada .zip
MAX_ZIP_ENTRADAS = 2000

NS = "{http://www.portalfiscal.inf.br/nfe}"
AUTORIZADA = {"100", "150"}           # 150 = autorizada fora de prazo
DENEGADA = {"110", "301", "302", "303"}
CANCELAMENTO = {"110111", "110112"}   # cancelamento e cancelamento por substituição
EVENTO_HOMOLOGADO = {"135", "136", "155"}
MODELOS = {"55": "NF-e", "65": "NFC-e"}
TP_EMIS = {"2": "FS-IA", "3": "SCAN", "4": "EPEC", "5": "FS-DA", "6": "SVC-AN", "7": "SVC-RS", "9": "offline NFC-e"}

_ocupado = threading.Lock()
_log = logging.getLogger(__name__)


class ErroDanfe(ValueError):
    """Erro mostrado ao usuário como está."""


# ------------------------------------------------------------------------------------------------ entrada
def _nome(nome: str) -> str:
    return Path((nome or "arquivo").replace("\\", "/")).name[:150] or "arquivo"


def abrir_enviados(enviados: List[Tuple[str, bytes]]) -> Tuple[List[Tuple[str, bytes]], List[str]]:
    """Separa os XMLs (soltos ou dentro de .zip). Devolve (xmls, ignorados)."""
    if not enviados:
        raise ErroDanfe("Selecione os XMLs ou um arquivo .zip.")
    if len(enviados) > MAX_ENVIADOS:
        raise ErroDanfe(f"Limite: {MAX_ENVIADOS} arquivos por envio (use um .zip).")
    if sum(len(c) for _, c in enviados) > MAX_TOTAL:
        raise ErroDanfe("Limite: 30 MB por envio.")
    xmls: List[Tuple[str, bytes]] = []
    ignorados: List[str] = []
    for nome, conteudo in enviados:
        nome = _nome(nome)
        ext = Path(nome).suffix.lower()
        if ext == ".xml":
            xmls.append((nome, conteudo))
        elif ext == ".zip":
            xmls.extend(_abrir_zip(nome, conteudo, ignorados))
        else:
            ignorados.append(f"{nome}: não é .xml nem .zip.")
        if len(xmls) > MAX_NOTAS * 2:
            raise ErroDanfe(f"Limite: {MAX_NOTAS} notas por lote.")
    if not xmls:
        raise ErroDanfe("Nenhum XML encontrado nos arquivos enviados.")
    return xmls, ignorados


def _abrir_zip(nome: str, conteudo: bytes, ignorados: List[str]) -> List[Tuple[str, bytes]]:
    try:
        z = zipfile.ZipFile(io.BytesIO(conteudo))
    except zipfile.BadZipFile:
        raise ErroDanfe(f"{nome}: .zip inválido.") from None
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > MAX_ZIP_ENTRADAS or sum(i.file_size for i in infos) > MAX_ZIP_EXPANDIDO:
            raise ErroDanfe(f"{nome}: o .zip passa do limite (60 MB descompactado, {MAX_ZIP_ENTRADAS} arquivos).")
        saida = []
        for info in infos:
            interno = _nome(info.filename)
            if Path(interno).suffix.lower() != ".xml":
                ignorados.append(f"{nome} › {interno}: não é .xml (zip dentro de zip não é aberto).")
                continue
            if info.file_size > MAX_XML:
                ignorados.append(f"{nome} › {interno}: XML acima de 2 MB.")
                continue
            try:
                with z.open(info) as f:
                    dados = f.read(MAX_XML + 1)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError):
                ignorados.append(f"{nome} › {interno}: não foi possível extrair (protegido por senha ou corrompido).")
                continue
            if len(dados) > MAX_XML:
                ignorados.append(f"{nome} › {interno}: XML acima de 2 MB.")
                continue
            saida.append((interno, dados))
        return saida


# ------------------------------------------------------------------------------------------------ leitura do XML
def _raiz(conteudo: bytes) -> ET.Element:
    if len(conteudo) > MAX_XML:
        raise ErroDanfe("XML acima de 2 MB.")
    if b"\x00" in conteudo or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", conteudo, re.I):
        raise ErroDanfe("XML com DTD, entidade ou codificação UTF-16 não é aceito.")
    try:
        return ET.fromstring(conteudo)
    except ET.ParseError:
        raise ErroDanfe("XML corrompido ou incompleto.") from None


def _t(no: Optional[ET.Element], caminho: str) -> str:
    if no is None:
        return ""
    return (no.findtext("/".join(NS + p for p in caminho.split("/"))) or "").strip()


def _ler(nome: str, conteudo: bytes) -> dict:
    """Uma entrada do lote: nota, evento de cancelamento ou recusa (nunca lança exceção)."""
    try:
        raiz = _raiz(conteudo)
    except ErroDanfe as exc:
        return {"tipo": "recusado", "arquivo": nome, "motivo": str(exc)}
    tag = raiz.tag.replace(NS, "")
    if tag == "procEventoNFe":
        inf = raiz.find(f"{NS}evento/{NS}infEvento")
        ret = raiz.find(f"{NS}retEvento/{NS}infEvento")
        tipo, chave = _t(inf, "tpEvento"), _t(inf, "chNFe")
        if tipo in CANCELAMENTO and _t(ret, "cStat") in EVENTO_HOMOLOGADO and re.fullmatch(r"\d{44}", chave):
            return {"tipo": "cancelamento", "arquivo": nome, "chave": chave}
        return {"tipo": "ignorado", "arquivo": nome,
                "motivo": "Evento que não é cancelamento homologado (ex.: carta de correção): não muda o DANFE."}
    if tag in {"resNFe", "resEvento"}:
        return {"tipo": "recusado", "arquivo": nome, "motivo": "Resumo da NF-e, não o XML completo: baixe o XML da nota."}
    nfe = raiz if tag == "NFe" else raiz.find(NS + "NFe") if tag == "nfeProc" else None
    inf = nfe.find(NS + "infNFe") if nfe is not None else None
    if inf is None:
        return {"tipo": "recusado", "arquivo": nome, "motivo": "Não é XML de NF-e/NFC-e (nfeProc ou NFe)."}
    chave = inf.get("Id", "")[3:]
    if not re.fullmatch(r"\d{44}", chave):
        return {"tipo": "recusado", "arquivo": nome, "motivo": "Chave de acesso (Id do infNFe) inválida."}
    modelo = _t(inf, "ide/mod")
    if modelo not in MODELOS:
        return {"tipo": "recusado", "arquivo": nome, "chave": chave, "motivo": f"Modelo {modelo or 'ausente'}: só NF-e (55) e NFC-e (65)."}
    avisos: List[str] = []
    prot = raiz.find(f"{NS}protNFe/{NS}infProt") if tag == "nfeProc" else None
    if prot is None:
        avisos.append("Sem protocolo de autorização no XML: o DANFE sai com a marca SEM VALOR FISCAL.")
    else:
        cstat = _t(prot, "cStat")
        if _t(prot, "chNFe") and _t(prot, "chNFe") != chave:
            return {"tipo": "recusado", "arquivo": nome, "chave": chave, "motivo": "Chave do protocolo diferente da chave da nota."}
        if cstat in DENEGADA:
            return {"tipo": "recusado", "arquivo": nome, "chave": chave, "motivo": f"NF-e denegada (cStat {cstat}): não tem DANFE válido."}
        if cstat not in AUTORIZADA:
            return {"tipo": "recusado", "arquivo": nome, "chave": chave,
                    "motivo": f"Protocolo sem autorização de uso (cStat {cstat or 'ausente'})."}
    if _t(inf, "ide/tpAmb") == "2":
        avisos.append("Emitida em homologação (teste): o DANFE sai com a marca SEM VALOR FISCAL.")
    tp_emis = _t(inf, "ide/tpEmis")
    if tp_emis and tp_emis != "1":
        avisos.append(f"Emitida em contingência ({TP_EMIS.get(tp_emis, 'tpEmis ' + tp_emis)}): o DANFE gerado não traz a "
                      "mensagem de contingência. Confira antes de usar.")
    emissao = _t(inf, "ide/dhEmi") or _t(inf, "ide/dEmi")
    itens = len(inf.findall(NS + "det"))
    return {"tipo": "nota", "arquivo": nome, "chave": chave, "modelo": modelo, "modelo_nome": MODELOS[modelo],
            "numero": _t(inf, "ide/nNF"), "serie": _t(inf, "ide/serie"), "emissao": emissao[:10],
            "emitente": _t(inf, "emit/xNome"), "emitente_doc": _t(inf, "emit/CNPJ") or _t(inf, "emit/CPF"),
            "destinatario": _t(inf, "dest/xNome"), "valor": _t(inf, "total/ICMSTot/vNF"), "itens": itens,
            "cancelada": False, "avisos": avisos, "_xml": conteudo}


def analisar(enviados: List[Tuple[str, bytes]]) -> dict:
    """Confere o lote sem gerar PDF. As notas trazem '_xml' (fica só no servidor, a rota não devolve)."""
    xmls, ignorados = abrir_enviados(enviados)
    notas: List[dict] = []
    recusados: List[dict] = []
    cancelamentos: Dict[str, str] = {}
    por_chave: Dict[str, dict] = {}
    for nome, conteudo in xmls:
        r = _ler(nome, conteudo)
        if r["tipo"] == "nota":
            if r["chave"] in por_chave:
                recusados.append({"arquivo": nome, "chave": r["chave"],
                                  "motivo": f"Mesma chave de {por_chave[r['chave']]['arquivo']}: gerada uma vez só."})
                continue
            por_chave[r["chave"]] = r
            notas.append(r)
        elif r["tipo"] == "cancelamento":
            cancelamentos[r["chave"]] = nome
        elif r["tipo"] == "ignorado":
            ignorados.append(f"{nome}: {r['motivo']}")
        else:
            recusados.append(r)
    for chave, arquivo in cancelamentos.items():
        if chave in por_chave:
            por_chave[chave]["cancelada"] = True
            por_chave[chave]["avisos"].insert(0, f"Cancelada (evento em {arquivo}): o DANFE sai com a marca CANCELADA.")
        else:
            ignorados.append(f"{arquivo}: cancelamento da chave {chave}, cuja nota não veio no lote.")
    if len(notas) > MAX_NOTAS:
        raise ErroDanfe(f"Limite: {MAX_NOTAS} notas por lote ({len(notas)} enviadas). Divida em lotes menores.")
    itens = sum(n["itens"] for n in notas)
    if itens > MAX_ITENS:
        raise ErroDanfe(f"Limite: {MAX_ITENS} itens somados por lote ({itens} enviados). Divida em lotes menores.")
    notas.sort(key=lambda n: (n["emissao"], n["emitente_doc"], n["modelo"], n["serie"].zfill(3), n["numero"].zfill(9)))
    for n in notas:
        n["situacao"] = "Aviso" if n["avisos"] else "OK"
    return {"notas": notas, "recusados": recusados, "ignorados": ignorados,
            "resumo": {"notas": len(notas), "avisos": sum(1 for n in notas if n["avisos"]),
                       "canceladas": sum(1 for n in notas if n["cancelada"]), "recusados": len(recusados),
                       "ignorados": len(ignorados), "itens": itens}}


def publico(analise: dict) -> dict:
    """O que vai para a tela (sem o conteúdo dos XMLs)."""
    return {**analise, "notas": [{k: v for k, v in n.items() if not k.startswith("_")} for n in analise["notas"]]}


# ------------------------------------------------------------------------------------------------ geração
def _pdf(nota: dict) -> bytes:
    if nota["modelo"] == "65":
        from brazilfiscalreport.danfce import Danfce, DanfceConfig
        return bytes(Danfce(xml=nota["_xml"], config=DanfceConfig(watermark_cancelled=nota["cancelada"])).output())
    from brazilfiscalreport.danfe import Danfe, DanfeConfig
    return bytes(Danfe(xml=nota["_xml"], config=DanfeConfig(watermark_cancelled=nota["cancelada"])).output())


def disponivel() -> bool:
    try:
        import brazilfiscalreport  # noqa: F401
        return True
    except ImportError:
        return False


def gerar(analise: dict, formato: str, agora: Optional[dt.datetime] = None,
          executar: Optional[Callable] = None) -> Tuple[bytes, str, str, int]:
    """Gera o lote: (conteudo, nome do arquivo, mimetype, notas que falharam na geração).
    `executar(funcao, *args)` roda a montagem dos PDFs fora do processo do servidor (trabalhos.Trabalhos.executar,
    03/12/2026); sem ele, roda aqui. A trava "um lote por vez" fica sempre neste processo."""
    if formato not in {"zip", "pdf"}:
        raise ErroDanfe("Formato inválido.")
    if not analise["notas"]:
        raise ErroDanfe("Nenhuma nota válida para gerar o DANFE.")
    if not disponivel():
        raise ErroDanfe("Biblioteca do DANFE não instalada no servidor (pip install -r requirements.txt).")
    if not _ocupado.acquire(blocking=False):
        raise ErroDanfe("Outro lote de DANFE está sendo gerado agora. Tente de novo em instantes.")
    try:
        resultado = (executar or _chamar)(montar, analise, formato, agora or dt.datetime.now())
    finally:
        _ocupado.release()
    if resultado is None:
        raise ErroDanfe("Nenhum DANFE pôde ser gerado a partir dos XMLs enviados.")
    return resultado


def _chamar(funcao: Callable, *args):
    return funcao(*args)


def montar(analise: dict, formato: str, agora: dt.datetime) -> Optional[Tuple[bytes, str, str, int]]:
    """Monta os PDFs e o arquivo final (pode rodar em outro processo: só recebe e devolve dados simples).
    None = nenhuma nota gerada."""
    gerados: List[Tuple[dict, bytes]] = []
    falhas: List[dict] = []
    for nota in analise["notas"]:
        try:
            gerados.append((nota, _pdf(nota)))
        except Exception:   # a biblioteca pode não aceitar um XML fora do padrão: a nota sai no relatório
            _log.exception("DANFE não gerado: %s", nota["chave"])
            falhas.append({"arquivo": nota["arquivo"], "chave": nota["chave"],
                           "motivo": "A biblioteca não conseguiu montar o DANFE deste XML."})
    if not gerados:
        return None
    carimbo = agora.strftime("%Y%m%d-%H%M")
    base = f"DANFEs_{len(gerados)}_notas_{carimbo}"
    if formato == "pdf":
        from pypdf import PdfReader, PdfWriter
        escritor = PdfWriter()
        for _, pdf in gerados:
            escritor.append(PdfReader(io.BytesIO(pdf)))
        saida = io.BytesIO()
        escritor.write(saida)
        return saida.getvalue(), base + ".pdf", "application/pdf", len(falhas)
    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as z:
        for nota, pdf in gerados:
            z.writestr(f"{nota['chave']}.pdf", pdf)
        z.writestr("Relatorio_DANFE.txt", relatorio(analise, gerados, falhas, carimbo).encode("utf-8-sig"))
    return saida.getvalue(), base + ".zip", "application/zip", len(falhas)


def relatorio(analise: dict, gerados: List[Tuple[dict, bytes]], falhas: List[dict], carimbo: str) -> str:
    linhas = [f"DANFE em lote - Sistema de Gestão Contábil e Fiscal - {carimbo}",
              f"Gerados: {len(gerados)} | Não gerados: {len(falhas) + len(analise['recusados'])} | "
              f"Ignorados: {len(analise['ignorados'])}", ""]
    if gerados:
        linhas.append("GERADOS (arquivo PDF = chave de acesso)")
        for nota, _ in gerados:
            linhas.append(f"{nota['chave']} | {nota['modelo_nome']} {nota['numero']} série {nota['serie']} | "
                          f"{nota['emissao']} | {nota['emitente']} | {nota['arquivo']}")
            linhas.extend(f"    AVISO: {a}" for a in nota["avisos"])
        linhas.append("")
    if falhas or analise["recusados"]:
        linhas.append("NÃO GERADOS")
        for r in analise["recusados"] + falhas:
            linhas.append(f"{r['arquivo']} | {r.get('chave', '')} | {r['motivo']}")
        linhas.append("")
    if analise["ignorados"]:
        linhas.append("IGNORADOS")
        linhas.extend(analise["ignorados"])
    return "\r\n".join(linhas) + "\r\n"
