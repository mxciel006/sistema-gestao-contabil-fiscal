"""DANFE em lote: dados inteiramente fictícios (CNPJs inventados). Conferência, recusas, cancelamento, ZIP/PDF e acesso."""
import io
import pathlib
import sys
import zipfile

import pytest
from pypdf import PdfReader

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import danfe_lote as d
from test_sistema_web import ctx, admin_logado, colaborador_logado  # noqa: F401

pytest.importorskip("brazilfiscalreport")

EMIT, DEST = "11222333000181", "44555666000199"


def _dv(ch43):
    s = sum(int(c) * (2 + i % 8) for i, c in enumerate(reversed(ch43)))
    return "0" if s % 11 < 2 else str(11 - s % 11)


def chave(n, mod="55", tpemis="1", aamm="2611"):
    ch43 = "31" + aamm + EMIT + mod + "001" + f"{n:09d}" + tpemis + f"{n:08d}"
    return ch43 + _dv(ch43)


def nfe(n=1, itens=2, mod="55", tpemis="1", prot=True, cstat="100", tpamb="1", data="2026-11-10T10:00:00-03:00",
        ch_prot=None):
    ch = chave(n, mod, tpemis)
    det = "".join(
        f'<det nItem="{i}"><prod><cProd>P{i}</cProd><cEAN>SEM GTIN</cEAN><xProd>PRODUTO FICTICIO {i}</xProd>'
        "<NCM>22030000</NCM><CFOP>5102</CFOP><uCom>UN</uCom><qCom>1.0000</qCom><vUnCom>10.00</vUnCom><vProd>10.00</vProd>"
        "<cEANTrib>SEM GTIN</cEANTrib><uTrib>UN</uTrib><qTrib>1.0000</qTrib><vUnTrib>10.00</vUnTrib><indTot>1</indTot></prod>"
        "<imposto><ICMS><ICMS00><orig>0</orig><CST>00</CST><modBC>3</modBC><vBC>10.00</vBC><pICMS>18.00</pICMS>"
        "<vICMS>1.80</vICMS></ICMS00></ICMS><PIS><PISNT><CST>07</CST></PISNT></PIS><COFINS><COFINSNT><CST>07</CST>"
        "</COFINSNT></COFINS></imposto></det>" for i in range(1, itens + 1))
    tot = f"{10 * itens}.00"
    corpo = (
        f'<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe versao="4.00" Id="NFe{ch}"><ide><cUF>31</cUF>'
        f"<cNF>{n:08d}</cNF><natOp>VENDA</natOp><mod>{mod}</mod><serie>1</serie><nNF>{n}</nNF><dhEmi>{data}</dhEmi>"
        f"<tpNF>1</tpNF><idDest>1</idDest><cMunFG>3106200</cMunFG><tpImp>{4 if mod == '65' else 1}</tpImp>"
        f"<tpEmis>{tpemis}</tpEmis><cDV>{ch[-1]}</cDV><tpAmb>{tpamb}</tpAmb><finNFe>1</finNFe><indFinal>1</indFinal>"
        "<indPres>1</indPres><procEmi>0</procEmi><verProc>1</verProc></ide>"
        f"<emit><CNPJ>{EMIT}</CNPJ><xNome>EMITENTE FICTICIO LTDA</xNome><enderEmit><xLgr>RUA EXEMPLO</xLgr><nro>1</nro>"
        "<xBairro>CENTRO</xBairro><cMun>3106200</cMun><xMun>BELO HORIZONTE</xMun><UF>MG</UF><CEP>30000000</CEP>"
        "</enderEmit><IE>0012345670001</IE><CRT>3</CRT></emit>"
        f"<dest><CNPJ>{DEST}</CNPJ><xNome>DESTINATARIO FICTICIO LTDA</xNome><enderDest><xLgr>AV TESTE</xLgr><nro>2</nro>"
        "<xBairro>BAIRRO</xBairro><cMun>3106200</cMun><xMun>BELO HORIZONTE</xMun><UF>MG</UF><CEP>30100000</CEP>"
        f"</enderDest><indIEDest>9</indIEDest></dest>{det}<total><ICMSTot><vBC>{tot}</vBC><vICMS>0.00</vICMS>"
        "<vICMSDeson>0.00</vICMSDeson><vFCP>0.00</vFCP><vBCST>0.00</vBCST><vST>0.00</vST><vFCPST>0.00</vFCPST>"
        f"<vFCPSTRet>0.00</vFCPSTRet><vProd>{tot}</vProd><vFrete>0.00</vFrete><vSeg>0.00</vSeg><vDesc>0.00</vDesc>"
        "<vII>0.00</vII><vIPI>0.00</vIPI><vIPIDevol>0.00</vIPIDevol><vPIS>0.00</vPIS><vCOFINS>0.00</vCOFINS>"
        f"<vOutro>0.00</vOutro><vNF>{tot}</vNF></ICMSTot></total><transp><modFrete>9</modFrete></transp>"
        f"<pag><detPag><tPag>01</tPag><vPag>{tot}</vPag></detPag></pag><infAdic><infCpl>NOTA FICTICIA</infCpl></infAdic>"
        "</infNFe></NFe>")
    if not prot:
        return ('<?xml version="1.0" encoding="UTF-8"?>' + corpo).encode()
    protocolo = (f'<protNFe versao="4.00"><infProt><tpAmb>{tpamb}</tpAmb><verAplic>T</verAplic><chNFe>{ch_prot or ch}</chNFe>'
                 f"<dhRecbto>{data}</dhRecbto><nProt>131260000000001</nProt><digVal>x</digVal><cStat>{cstat}</cStat>"
                 "<xMotivo>Autorizado o uso da NF-e</xMotivo></infProt></protNFe>")
    return ('<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
            + corpo + protocolo + "</nfeProc>").encode()


def cancelamento(ch, tipo="110111", cstat="135"):
    return ('<procEventoNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.00"><evento versao="1.00">'
            f'<infEvento Id="ID{tipo}{ch}01"><chNFe>{ch}</chNFe><tpEvento>{tipo}</tpEvento></infEvento></evento>'
            f"<retEvento versao=\"1.00\"><infEvento><cStat>{cstat}</cStat><chNFe>{ch}</chNFe></infEvento></retEvento>"
            "</procEventoNFe>").encode()


def test_conferencia_classifica_notas_recusas_e_avisos():
    a = d.analisar([
        ("ok.xml", nfe(1)),
        ("repetida.xml", nfe(1)),
        ("sem_prot.xml", nfe(2, prot=False)),
        ("conting.xml", nfe(3, tpemis="5")),
        ("homolog.xml", nfe(4, tpamb="2")),
        ("denegada.xml", nfe(5, cstat="302")),
        ("rejeitada.xml", nfe(6, cstat="204")),
        ("prot_outra.xml", nfe(7, ch_prot=chave(99))),
        ("dtd.xml", b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'),
        ("quebrado.xml", b"<nfeProc><NFe>"),
        ("outro.xml", b"<qualquer/>"),
        ("leia.txt", b"texto"),
    ])
    assert [n["arquivo"] for n in a["notas"]] == ["ok.xml", "sem_prot.xml", "conting.xml", "homolog.xml"]
    situacao = {n["arquivo"]: (n["situacao"], " ".join(n["avisos"])) for n in a["notas"]}
    assert situacao["ok.xml"] == ("OK", "")
    assert "SEM VALOR FISCAL" in situacao["sem_prot.xml"][1]
    assert "FS-DA" in situacao["conting.xml"][1] and "contingência" in situacao["conting.xml"][1]
    assert "homologação" in situacao["homolog.xml"][1]
    motivos = {r["arquivo"]: r["motivo"] for r in a["recusados"]}
    assert set(motivos) == {"repetida.xml", "denegada.xml", "rejeitada.xml", "prot_outra.xml", "dtd.xml", "quebrado.xml",
                            "outro.xml"}
    assert "denegada" in motivos["denegada.xml"] and "204" in motivos["rejeitada.xml"] and "DTD" in motivos["dtd.xml"]
    assert any("leia.txt" in i for i in a["ignorados"])
    publico = d.publico(a)
    assert all("_xml" not in n for n in publico["notas"]) and publico["resumo"]["notas"] == 4


def test_cancelamento_no_lote_marca_a_nota_e_cce_e_ignorada():
    ch = chave(1)
    a = d.analisar([("nf.xml", nfe(1)), ("canc.xml", cancelamento(ch)), ("cce.xml", cancelamento(ch, "110110")),
                    ("canc_orfao.xml", cancelamento(chave(50))), ("canc_rejeitado.xml", cancelamento(chave(1), cstat="573"))])
    nota = a["notas"][0]
    assert nota["cancelada"] and "CANCELADA" in nota["avisos"][0] and a["resumo"]["canceladas"] == 1
    assert any("cce.xml" in i for i in a["ignorados"]) and any("canc_orfao.xml" in i for i in a["ignorados"])
    conteudo, nome, tipo, falhas = d.gerar(a, "pdf")
    texto = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(conteudo)).pages)
    assert "CANCELADA" in texto and tipo == "application/pdf" and falhas == 0


def test_zip_de_entrada_e_limites():
    pacote = io.BytesIO()
    with zipfile.ZipFile(pacote, "w") as z:
        z.writestr("pasta/a.xml", nfe(1))
        z.writestr("b.xml", nfe(2))
        z.writestr("c.pdf", b"%PDF")
    a = d.analisar([("lote.zip", pacote.getvalue())])
    assert len(a["notas"]) == 2 and any("c.pdf" in i for i in a["ignorados"])
    with pytest.raises(d.ErroDanfe, match="zip inválido"):
        d.analisar([("x.zip", b"nada")])
    with pytest.raises(d.ErroDanfe, match="Nenhum XML"):
        d.analisar([("x.txt", b"nada")])
    with pytest.raises(d.ErroDanfe, match="Selecione"):
        d.analisar([])


def test_limite_de_notas_e_itens(monkeypatch):
    monkeypatch.setattr(d, "MAX_NOTAS", 2)
    with pytest.raises(d.ErroDanfe, match="2 notas"):
        d.analisar([(f"{i}.xml", nfe(i)) for i in range(1, 4)])
    monkeypatch.setattr(d, "MAX_NOTAS", 300)
    monkeypatch.setattr(d, "MAX_ITENS", 3)
    with pytest.raises(d.ErroDanfe, match="itens"):
        d.analisar([("1.xml", nfe(1, itens=2)), ("2.xml", nfe(2, itens=2))])


def test_gera_zip_com_um_pdf_por_chave_e_relatorio():
    a = d.analisar([("a.xml", nfe(1)), ("b.xml", nfe(2, mod="65")), ("ruim.xml", nfe(3, cstat="302"))])
    conteudo, nome, tipo, falhas = d.gerar(a, "zip")
    assert nome.startswith("DANFEs_2_notas_") and nome.endswith(".zip") and tipo == "application/zip" and falhas == 0
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        nomes = set(z.namelist())
        assert nomes == {chave(1) + ".pdf", chave(2, "65") + ".pdf", "Relatorio_DANFE.txt"}
        assert z.read(chave(1) + ".pdf").startswith(b"%PDF")
        rel = z.read("Relatorio_DANFE.txt").decode("utf-8-sig")
    assert "NÃO GERADOS" in rel and "ruim.xml" in rel and "denegada" in rel


def test_pdf_unico_junta_todas_as_paginas_e_falha_da_biblioteca_vai_ao_relatorio(monkeypatch):
    a = d.analisar([("a.xml", nfe(1)), ("b.xml", nfe(2))])
    conteudo, _, _, falhas = d.gerar(a, "pdf")
    assert len(PdfReader(io.BytesIO(conteudo)).pages) == 2 and falhas == 0
    original = d._pdf
    monkeypatch.setattr(d, "_pdf", lambda n: (_ for _ in ()).throw(RuntimeError()) if n["numero"] == "2" else original(n))
    conteudo, nome, _, falhas = d.gerar(a, "zip")
    assert falhas == 1 and nome.startswith("DANFEs_1_notas_")
    with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
        assert "não conseguiu montar" in z.read("Relatorio_DANFE.txt").decode("utf-8-sig")
    with pytest.raises(d.ErroDanfe, match="Formato"):
        d.gerar(a, "docx")


def test_um_lote_por_vez():
    a = d.analisar([("a.xml", nfe(1))])
    assert d._ocupado.acquire(blocking=False)
    try:
        with pytest.raises(d.ErroDanfe, match="Outro lote"):
            d.gerar(a, "zip")
    finally:
        d._ocupado.release()


def _post(c, rota, arquivos, csrf=None):
    with c.session_transaction() as s:
        token = s["csrf"] if csrf is None else csrf
    return c.post(rota, data={"csrf": token, "arquivos": [(io.BytesIO(b), n) for n, b in arquivos]},
                  content_type="multipart/form-data")


def test_http_acesso_fiscal_e_admin_sem_guardar_nada(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    html = admin.get("/fiscal/calculos?aba=danfe").get_data(as_text=True)
    assert 'id="calc-danfe"' in html and "danfe_lote.js" in html and "DANFE em lote" in html
    r = _post(admin, "/fiscal/danfe/analisar", [("a.xml", nfe(1))])
    assert r.status_code == 200 and r.get_json()["notas"][0]["chave"] == chave(1) and "_xml" not in r.get_json()["notas"][0]
    r = _post(admin, "/fiscal/danfe/pdf", [("a.xml", nfe(1))])
    assert r.status_code == 200 and r.data.startswith(b"%PDF") and r.headers["X-Danfe-Falhas"] == "0"
    assert "no-store" in r.headers["Cache-Control"]
    assert _post(admin, "/fiscal/danfe/zip", [("a.xml", nfe(1))]).mimetype == "application/zip"
    assert _post(admin, "/fiscal/danfe/docx", [("a.xml", nfe(1))]).status_code == 404
    assert _post(admin, "/fiscal/danfe/analisar", [("a.xml", nfe(1))], csrf="").status_code == 400
    assert _post(admin, "/fiscal/danfe/analisar", []).status_code == 400
    fiscal = colaborador_logado(app, admin, "Fiscal Teste", "fisteste", "FISCAL")
    dp = colaborador_logado(app, admin, "DP Teste", "dpteste", "DP")
    contabil = colaborador_logado(app, admin, "Contabil Teste", "ctbteste", "CONTABIL")
    assert _post(fiscal, "/fiscal/danfe/zip", [("a.xml", nfe(1))]).status_code == 200
    for outro in (dp, contabil):
        assert _post(outro, "/fiscal/danfe/analisar", [("a.xml", nfe(1))]).status_code == 403
        assert _post(outro, "/fiscal/danfe/pdf", [("a.xml", nfe(1))]).status_code == 403
    with fiscal.session_transaction() as s:
        assert not any("danfe" in k for k in s)
    r = admin.post("/fiscal/danfe/analisar", data=b"x" * (d.MAX_TOTAL + 1024 * 1024 + 1),
                   content_type="application/octet-stream")
    assert r.status_code == 413
