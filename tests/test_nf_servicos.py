"""NF de Serviços e Faturas (26/11/2026): extração (texto, XML, OCR), lote em rascunho, grade, vínculo por CNPJ,
retenções e exportação no lanctos.txt do ERP. Todos os documentos são fictícios."""
import io
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import db, nf_extrator as x  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx, na_carteira  # noqa: E402,F401

EMPRESA_DEMO = "12345678000195"


def test_credito_documental_unico_plano_razao_e_preservacao(ctx, tmp_path):
    from sistema_web import nf_servicos as ns
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    try:
        contas = [(EMPRESA_DEMO, "10", "3.1.01", "DESPESA", 1),
                  (EMPRESA_DEMO, "20", "2.1.3.01.001", "PRESTADOR CADASTRADO", 1),
                  (EMPRESA_DEMO, "21", "2.1.3.01.002", "OUTRO CADASTRO", 1),
                  (EMPRESA_DEMO, "165", "2.1.3.01", "FORNECEDORES", 0)]
        con.executemany("INSERT INTO planos_contas(empresa,codigo,classificacao,descricao,analitica) "
                        "VALUES (?,?,?,?,?)", contas)
        lid = ns.abrir_lote(con, EMPRESA_DEMO, "2026-10", "teste")
        html = admin.get(f"/contabil/nf/{lid}").get_data(as_text=True)
        assert "Conta crédito (fornecedor): importe o Balancete" in html
        # Documento na descrição do plano, mesmo com razão social diferente.
        con.execute("UPDATE planos_contas SET descricao = ? WHERE empresa = ? AND codigo = '20'",
                    ("CADASTRO 12.345.678/0001-95", EMPRESA_DEMO))
        s = ns.sugerir(con, EMPRESA_DEMO, "12345678000195", "NOME NOVO", tmp_path)
        assert s["conta_credito"] == "20" and "CNPJ/CPF" in s["sugestao"]
        con.execute("UPDATE planos_contas SET descricao = 'PRESTADOR CADASTRADO' WHERE codigo = '20'")
        def lancar(chave, credito, historico, empresa=EMPRESA_DEMO):
            con.execute("INSERT INTO lancamentos_contabeis(cnpj,competencia,data,debito,credito,valor,historico,"
                        "origem,chave,criado_em) VALUES (?,'2026-10','2026-10-10',10,?,'100',?,'TESTE',?,'2026-10-10')",
                        (empresa, credito, historico, chave))
        lancar("outro", 21, "SERVICO NOME NOVO", "99999999000199")
        lancar("unico", 20, "NF NOME NOVO")
        s = ns.sugerir(con, EMPRESA_DEMO, "", "NOME NOVO", tmp_path)
        assert s["conta_credito"] == "20" and "Razão" in s["sugestao"]
        vazio = ns.linha_manual(con, lid, "teste")
        manual = ns.linha_manual(con, lid, "teste")
        con.execute("UPDATE nf_linhas SET fornecedor='NOME NOVO' WHERE lote_id=?", (lid,))
        con.execute("UPDATE nf_linhas SET conta_credito='21' WHERE id=?", (manual,))
        ns.completar_lote(con, lid, tmp_path, "teste")
        assert con.execute("SELECT conta_credito FROM nf_linhas WHERE id=?", (vazio,)).fetchone()[0] == "20"
        assert " · sugerida" in admin.get(f"/contabil/nf/{lid}").get_data(as_text=True)
        assert con.execute("SELECT conta_credito FROM nf_linhas WHERE id=?", (manual,)).fetchone()[0] == "21"
        lancar("ambiguo", 21, "NF NOME NOVO")
        assert ns.sugerir(con, EMPRESA_DEMO, "", "NOME NOVO", tmp_path)["conta_credito"] == ""
        assert ns.sugerir(con, EMPRESA_DEMO, "", "NOME", tmp_path)["conta_credito"] == ""
        con.execute("DELETE FROM planos_contas WHERE empresa=?", (EMPRESA_DEMO,))
        assert ns.sugerir(con, EMPRESA_DEMO, "", "NOME NOVO", tmp_path)["conta_credito"] == ""
    finally:
        con.close()
def test_texto_retencoes_e_reparo_ocr():
    t = """NOTA FISCAL ELETRÔNICA DE SERVIÇOS - NFS-e
Número da NFS-e
45
Data de Emissão
10/10/2026
PRESTADOR 98.765.432/0001-98
CONSULTORIA EXEMPLO LTDA
TOMADOR 12.345.678/0001-95 EMPRESA DEMO INDUSTRIA LTDA
VALOR TOTAL DO SERVIÇO = R$ 1.000,00
INSS (R$) IRRF (R$) CSLL (R$) COFINS (R$) PIS/PASEP (R$) IPI (R$)
0,00 15,00 10,00 30,00 6,50 -
Valor Líquido da NFS-e R$ 938,50
"""
    e = x.extrair_texto(t, "x.pdf", EMPRESA_DEMO, "EMPRESA DEMO INDUSTRIA LTDA")
    assert (e.documento, e.fornecedor, e.numero, e.bruto, e.liquido) == ("98765432000198", "CONSULTORIA EXEMPLO LTDA",
                                                                        "45", 100000, 93850)
    assert (e.retencoes["irrf"], e.retencoes["csll"], e.retencoes["cofins"], e.retencoes["pis"]) == (1500, 1000, 3000, 650)
    assert "retencoes" not in e.conferir
    assert x.reparar_cnpj("13579246000107") == "13579246000101"           # OCR leu 7 no lugar de 1


def test_xml_abrasf_e_nacional():
    abrasf = b"""<?xml version="1.0"?><CompNfse xmlns="http://www.abrasf.org.br/nfse.xsd"><Nfse><InfNfse>
<Numero>000123</Numero><DataEmissao>2026-10-05T10:00:00</DataEmissao>
<Servico><Valores><ValorServicos>2000.00</ValorServicos><IssRetido>1</IssRetido><ValorIss>100.00</ValorIss>
<ValorIr>30.00</ValorIr><ValorLiquidoNfse>1870.00</ValorLiquidoNfse></Valores><Discriminacao>Manutencao</Discriminacao></Servico>
<PrestadorServico><IdentificacaoPrestador><Cnpj>98765432000198</Cnpj></IdentificacaoPrestador>
<RazaoSocial>PRESTADORA XML LTDA</RazaoSocial></PrestadorServico></InfNfse></Nfse></CompNfse>"""
    e = x.extrair_xml(abrasf, EMPRESA_DEMO)
    assert (e.numero, e.documento, e.fornecedor, e.bruto, e.liquido) == ("123", "98765432000198", "PRESTADORA XML LTDA",
                                                                       200000, 187000)
    assert (e.retencoes["iss"], e.retencoes["irrf"], str(e.emissao)) == (10000, 3000, "2026-10-05")
    nacional = b"""<NFSe xmlns="http://www.sped.fazenda.gov.br/nfse"><infNFSe><nNFSe>151</nNFSe>
<emit><CNPJ>24681357000140</CNPJ><xNome>HOTEL EXEMPLO LTDA</xNome></emit>
<DPS><infDPS><dhEmi>2026-01-16T10:20:27-03:00</dhEmi><serv><cServ><xDescServ>Hospedagem</xDescServ></cServ></serv>
<valores><vServPrest><vServ>1200.00</vServ></vServPrest><trib><tribMun><tpRetISSQN>1</tpRetISSQN></tribMun></trib>
</valores></infDPS></DPS><valores><vLiq>1200.00</vLiq></valores></infNFSe></NFSe>"""
    e = x.extrair_xml(nacional, EMPRESA_DEMO)
    assert (e.numero, e.documento, e.bruto, e.retencoes["iss"], e.descricao) == ("151", "24681357000140", 120000, 0,
                                                                               "Hospedagem")
    with pytest.raises(ValueError):
        x.extrair_xml(b'<!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>')


def xml_nf(numero, cnpj, valor, ir="0.00"):
    return f"""<CompNfse><Nfse><InfNfse><Numero>{numero}</Numero><DataEmissao>2026-10-05</DataEmissao>
<Servico><Valores><ValorServicos>{valor}</ValorServicos><ValorIr>{ir}</ValorIr></Valores>
<Discriminacao>Servico {numero}</Discriminacao></Servico><PrestadorServico><IdentificacaoPrestador><Cnpj>{cnpj}</Cnpj>
</IdentificacaoPrestador><RazaoSocial>FORNECEDOR {numero} LTDA</RazaoSocial></PrestadorServico></InfNfse></Nfse>
</CompNfse>""".encode()


def test_fluxo_web(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE empresas SET setor_contabil = 1 WHERE cnpj = ?", (EMPRESA_DEMO,))
    con.execute("INSERT INTO planos_contas_cargas (empresa, carregado_em, por, arquivo, contas) VALUES (?, '2026-11-26 "
                "08:00:00', 'teste', 'teste', 4)", (EMPRESA_DEMO,))
    con.executemany("INSERT INTO planos_contas (empresa, codigo, classificacao, descricao, analitica) VALUES (?, ?, ?, ?, ?)",
                    [(EMPRESA_DEMO, "374", "4.1.1.01", "SERVICOS DE TERCEIROS", 1), (EMPRESA_DEMO, "2300", "2.1.3.01.0300",
                     "FORNECEDOR 1 LTDA", 1), (EMPRESA_DEMO, "650", "2.1.4.01", "IRRF A RECOLHER", 1),
                     (EMPRESA_DEMO, "165", "2.1.3.01", "FORNECEDORES", 0)])
    con.close()
    tok = csrf(admin, "/contabil/nf")
    lid = int(admin.post("/contabil/nf", data={"csrf": tok, "empresa": EMPRESA_DEMO, "competencia": "2026-10"})
              .headers["Location"].rsplit("/", 1)[1])
    # mesmo empresa+competência reabre o rascunho
    assert admin.post("/contabil/nf", data={"csrf": tok, "empresa": EMPRESA_DEMO, "competencia": "2026-10"}).headers[
        "Location"].endswith(f"/contabil/nf/{lid}")
    tok = csrf(admin, f"/contabil/nf/{lid}")
    admin.post(f"/contabil/nf/{lid}/arquivos", content_type="multipart/form-data", data={"csrf": tok, "arquivos": [
        (io.BytesIO(xml_nf(1, "98765432000198", "1000.00", "15.00")), "nf1.xml"),
        (io.BytesIO(xml_nf(2, "45678901000175", "500.00")), "nf2.xml"),
        (io.BytesIO(xml_nf(2, "45678901000175", "500.00")), "repetido.xml"),
        (io.BytesIO(b"x"), "planilha.xlsx")]})
    app.extensions["leitor_nf"].processar_fila()
    ls = consulta(app, "SELECT * FROM nf_linhas WHERE lote_id = ? AND excluida = 0 ORDER BY id", lid)
    assert len(ls) == 2 and ls[0]["fornecedor"] == "FORNECEDOR 1 LTDA" and ls[0]["irrf"] == 1500
    assert ls[0]["conta_credito"] == "2300"                                   # pelo nome no grupo Fornecedores
    html = admin.get(f"/contabil/nf/{lid}").get_data(as_text=True)
    assert "Pendente" in html and "conta débito" in html
    # exportar sem contas: bloqueia
    tok = csrf(admin, f"/contabil/nf/{lid}")
    campos = {"csrf": tok, "exportar": "1"}
    for r in ls:
        i = r["id"]
        campos.update({f"numero_{i}": r["numero"], f"emissao_{i}": r["emissao"], f"fornecedor_{i}": r["fornecedor"],
                       f"documento_{i}": r["documento"], f"bruto_{i}": f"{r['bruto'] / 100:.2f}".replace(".", ","),
                       f"irrf_{i}": f"{r['irrf'] / 100:.2f}".replace(".", ","), f"conta_debito_{i}": "374",
                       f"conta_credito_{i}": "2300" if i == ls[0]["id"] else "", f"complemento_{i}": "NF teste"})
    r = admin.post(f"/contabil/nf/{lid}/salvar", data=campos)
    html = admin.get(r.headers["Location"].split("#")[0]).get_data(as_text=True)
    assert "exportação não foi feita" in html and "conta crédito" in html and "IRRF retido" in html
    # conta sintética recusada; contas de retenção
    campos[f"conta_credito_{ls[1]['id']}"] = "165"
    admin.post(f"/contabil/nf/{lid}/contas", data={"csrf": tok, "conta_irrf": "650", "historico": "77"})
    html = admin.get(admin.post(f"/contabil/nf/{lid}/salvar", data=campos).headers["Location"].split("#")[0]).get_data(
        as_text=True)
    assert "sintética" in html
    campos[f"conta_credito_{ls[1]['id']}"] = "2300"
    admin.post(f"/contabil/nf/{lid}/salvar", data=campos)
    txt = admin.get(f"/contabil/nf/{lid}/lanctos.txt").data.decode("cp1252").split("\r\n")
    assert txt[0] == "05/10/2026;374;;1000,00;77;NF teste;1;;;"
    assert txt[1] == "05/10/2026;;2300;985,00;77;NF teste;;;;" and txt[2].startswith("05/10/2026;;650;15,00;77;IRRF")
    assert txt[3] == "05/10/2026;374;2300;500,00;77;NF teste;1;;;"
    v = consulta(app, "SELECT * FROM nf_vinculos WHERE empresa = ? ORDER BY documento", EMPRESA_DEMO)
    assert [(r["documento"], r["conta_debito"], r["usos"]) for r in v] == [("45678901000175", "374", 1),
                                                                          ("98765432000198", "374", 1)]
    # próximo lote: sugere pelas contas aprendidas e avisa NF já exportada
    tok = csrf(admin, "/contabil/nf")
    lid2 = int(admin.post("/contabil/nf", data={"csrf": tok, "empresa": EMPRESA_DEMO, "competencia": "2026-11"})
               .headers["Location"].rsplit("/", 1)[1])
    tok = csrf(admin, f"/contabil/nf/{lid2}")
    admin.post(f"/contabil/nf/{lid2}/arquivos", content_type="multipart/form-data",
               data={"csrf": tok, "arquivos": [(io.BytesIO(xml_nf(2, "45678901000175", "500.00")), "nf2b.xml")]})
    app.extensions["leitor_nf"].processar_fila()
    r2 = consulta(app, "SELECT * FROM nf_linhas WHERE lote_id = ?", lid2)[0]
    assert (r2["conta_debito"], r2["conta_credito"]) == ("374", "2300") and "vínculo" in r2["sugestao"]
    assert f"NF já exportada no lote nº {lid}" in admin.get(f"/contabil/nf/{lid2}").get_data(as_text=True)
    # permissão: só o Contábil
    fis = colaborador_logado(app, admin, "Fabio Fiscal", "fabio", "FISCAL")
    assert fis.get("/contabil/nf").status_code == 403 and fis.get(f"/contabil/nf/{lid}/lanctos.txt").status_code == 403
    rob = colaborador_logado(app, admin, "Roberto Dias", "roberto", "CONTABIL")
    # carteira (02/12/2026): sem a empresa na carteira, o colaborador não vê nem abre
    assert rob.get(f"/contabil/nf/{lid}").status_code == 403
    pagina = rob.get("/contabil/nf").get_data(as_text=True)
    assert "Nenhuma empresa do Contábil está com você" in pagina and f'href="/contabil/nf/{lid}"' not in pagina
    tok_r = csrf(rob, "/contabil/nf")
    assert rob.post("/contabil/nf", data={"csrf": tok_r, "empresa": EMPRESA_DEMO, "competencia": "2026-12"}).status_code == 403
    assert rob.post(f"/empresas/{EMPRESA_DEMO}/plano", data={"csrf": tok_r}).status_code == 403
    na_carteira(app, "roberto", EMPRESA_DEMO)
    assert rob.get(f"/contabil/nf/{lid}").status_code == 200
    assert f'href="/contabil/nf/{lid}"' in rob.get("/contabil/nf").get_data(as_text=True)
    # Admin vê tudo; "Só minhas" filtra pela carteira dele (vazia)
    assert f'href="/contabil/nf/{lid}"' in admin.get("/contabil/nf").get_data(as_text=True)
    assert f'href="/contabil/nf/{lid}"' not in admin.get("/contabil/nf?minhas=1").get_data(as_text=True)

    # ---- trabalho simultâneo no mesmo lote (02/12/2026): nada é sobrescrito
    from sistema_web import nf_servicos as ns
    con = db.conectar(app.config["CAMINHO_DB"])
    linha = con.execute("SELECT * FROM nf_linhas WHERE lote_id = ?", (lid2,)).fetchone()
    vista = {"versao": linha["versao"], "assin": ns.assinatura(linha)}
    contas_v = ns.versao_contas(con, EMPRESA_DEMO)
    con.close()
    i = linha["id"]

    def grade(cliente, compl, versao=vista["versao"], assin=vista["assin"]):
        tk = csrf(cliente, f"/contabil/nf/{lid2}")
        d = {"csrf": tk, f"versao_{i}": versao, f"assin_{i}": assin, f"numero_{i}": linha["numero"],
             f"emissao_{i}": linha["emissao"], f"fornecedor_{i}": linha["fornecedor"], f"documento_{i}": linha["documento"],
             f"bruto_{i}": ns.fmt_valor(linha["bruto"]), f"conta_debito_{i}": linha["conta_debito"],
             f"conta_credito_{i}": linha["conta_credito"], f"complemento_{i}": compl}
        for k in ns.RET:
            d[f"{k}_{i}"] = ns.fmt_valor(linha[k])
        return cliente.post(f"/contabil/nf/{lid2}/salvar", data=d)

    grade(rob, "ALTERADO PELO ROBERTO")                            # Roberto grava primeiro
    r = grade(admin, "ALTERADO PELO ADMIN")                        # Admin, com a versão antiga: conflito
    html = admin.get(r.headers["Location"].split("#")[0]).get_data(as_text=True)
    assert "NÃO foram gravadas" in html and "Roberto Dias" in html
    assert consulta(app, "SELECT complemento FROM nf_linhas WHERE id = ?", i)[0]["complemento"] == "ALTERADO PELO ROBERTO"
    grade(admin, linha["complemento"])                             # Admin não mexeu na linha: fica a do Roberto, sem aviso
    assert consulta(app, "SELECT complemento FROM nf_linhas WHERE id = ?", i)[0]["complemento"] == "ALTERADO PELO ROBERTO"
    # contas da empresa: quem salva com a tela antiga não sobrescreve
    tk = csrf(rob, f"/contabil/nf/{lid2}")
    rob.post(f"/contabil/nf/{lid2}/contas", data={"csrf": tk, "versao_contas": contas_v, "conta_irrf": "650",
                                                  "historico": "88"})
    tk = csrf(admin, f"/contabil/nf/{lid2}")
    r = admin.post(f"/contabil/nf/{lid2}/contas", data={"csrf": tk, "versao_contas": contas_v, "conta_irrf": "650",
                                                        "historico": "99"})
    assert "foram alteradas por Roberto Dias" in admin.get(f"/contabil/nf/{lid2}").get_data(as_text=True)
    assert consulta(app, "SELECT historico FROM nf_contas WHERE empresa = ?", EMPRESA_DEMO)[0]["historico"] == "88"


def test_fila_justa_reveza_lotes(ctx):
    """Lote grande enviado antes não segura o lote de outra pessoa: as leituras revezam entre os lotes."""
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE empresas SET setor_contabil = 1 WHERE cnpj = ?", (EMPRESA_DEMO,))
    con.close()
    leitor = app.extensions["leitor_nf"]
    leitor.processar_fila = lambda: 0      # as threads em segundo plano não leem durante o teste (ordem determinística)
    tok = csrf(admin, "/contabil/nf")
    lotes = [int(admin.post("/contabil/nf", data={"csrf": tok, "empresa": EMPRESA_DEMO, "competencia": c})
                 .headers["Location"].rsplit("/", 1)[1]) for c in ("2026-09", "2026-10")]
    tok = csrf(admin, f"/contabil/nf/{lotes[0]}")
    admin.post(f"/contabil/nf/{lotes[0]}/arquivos", content_type="multipart/form-data", data={"csrf": tok, "arquivos": [
        (io.BytesIO(xml_nf(n, "98765432000198", "100.00")), f"a{n}.xml") for n in (1, 2, 3)]})
    admin.post(f"/contabil/nf/{lotes[1]}/arquivos", content_type="multipart/form-data", data={"csrf": tok, "arquivos": [
        (io.BytesIO(xml_nf(9, "45678901000175", "50.00")), "b9.xml")]})
    ordem, ler = [], leitor._ler
    leitor._ler = lambda con, r: (ordem.append(r["lote_id"]), ler(con, r))
    try:
        type(leitor).processar_fila(leitor)
    finally:
        leitor._ler = ler
        del leitor.processar_fila
    assert ordem == [lotes[0], lotes[1], lotes[0], lotes[0]]
    from sistema_web import nf_servicos as ns
    assert ns.N_LEITORES == 2


# ------------------------------------------------------------------ 27/11/2026: nome sanitizado, bruto, Razão
def test_nome_busca_tira_documento_do_mei():
    from sistema_web.nf_servicos import nome_busca
    assert nome_busca("12.345.678 FULANO DE TAL SILVA") == "FULANO DE TAL SILVA"
    assert nome_busca("11.222.333/0001-81 BELTRANO DE SOUZA") == "BELTRANO DE SOUZA"
    assert nome_busca("PROFESSOR MENDONCA -") == "PROFESSOR MENDONCA"
    assert nome_busca("FULANO DE TAL 111.444.777-35") == "FULANO DE TAL"


def test_bruto_nfse_nacional_e_fallback_no_liquido():
    nacional = ("VALOR TOTAL DA NFS-e VALOR DA OPERAÇÃO / SERVIÇO\nR$ 7.213,45\nDesconto Incondicionado\n-\n"
                "VALOR LÍQUIDO DA NFS-e\nR$ 7.213,45\n")
    e = x.extrair_texto(nacional)
    x.bruto_pelo_liquido(e)
    assert (e.bruto, e.bruto_do_liquido) == (721345, False)
    # "Valor do serviço R$ 0,00" não conta como bruto; o rótulo seguinte com valor vale
    e = x.extrair_texto("VALOR TOTAL DO SERVIÇO = R$ 0,00\nVALOR TOTAL DA NOTA - R$ 640,02\n")
    assert e.bruto == 64002
    # sem bruto no documento: usa o líquido e marca para conferir
    e = x.extrair_texto("Detalhamento\nValor Líquido 3.878,00\n")
    x.bruto_pelo_liquido(e)
    assert (e.bruto, e.bruto_do_liquido) == (387800, True) and "valor bruto = líquido" in e.conferir
    assert "valor" not in e.conferir


def razao_xlsx(cnpj_fmt="12.345.678/0001-95") -> bytes:
    import datetime as dt
    import openpyxl
    d = dt.datetime
    linhas = [
        ["Empresa:", "EMPRESA TESTE LTDA"], ["C.N.P.J.:", cnpj_fmt], ["Período:", "01/01/2026 - 31/10/2026"], ["RAZÃO"],
        ["Data", "Número", "Histórico", "Cta.C.Part.", "Débito", "Crédito", "Saldo"],
        ["Conta:", 10, "5.1.3.02.0008", "SERVICO OBRA CIVIL"],
        [d(2026, 9, 5), 501, "NF 1 PRESTADOR TESTE", 20, 100.0, None, 100.0],
        [d(2026, 10, 5), 502, "NF 2 PRESTADOR TESTE", 20, 50.0, None, 150.0],
        ["Conta:", 11, "5.1.3.02.0012", "INSTALADORES"],
        [d(2026, 8, 5), 503, "NF 3 PRESTADOR TESTE", 20, 70.0, None, 70.0],
        ["Conta:", 20, "2.1.3.01.0300", "PRESTADOR TESTE"],
        [d(2026, 9, 5), 501, "NF 1 PRESTADOR TESTE", 10, None, 100.0, -100.0],
        [d(2026, 10, 5), 502, "NF 2 PRESTADOR TESTE", 10, None, 50.0, -150.0],
        [d(2026, 8, 5), 503, "NF 3 PRESTADOR TESTE", 11, None, 70.0, -220.0],
    ]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Razão"
    for l in linhas:
        ws.append(l)
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_razao_sugere_debito_e_completar_campos_vazios(ctx, tmp_path):
    from sistema_web import nf_servicos as ns
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE empresas SET setor_contabil = 1 WHERE cnpj = ?", (EMPRESA_DEMO,))
    con.execute("INSERT INTO planos_contas_cargas (empresa, carregado_em, por, arquivo, contas) VALUES (?, '2026-11-27 "
                "08:00:00', 'teste', 'teste', 5)", (EMPRESA_DEMO,))
    con.executemany("INSERT INTO planos_contas (empresa, codigo, classificacao, descricao, analitica) VALUES (?, ?, ?, ?, ?)",
                    [(EMPRESA_DEMO, "10", "5.1.3.02.0008", "SERVICO OBRA CIVIL", 1), (EMPRESA_DEMO, "11", "5.1.3.02.0012", "INSTALADORES", 1),
                     (EMPRESA_DEMO, "20", "2.1.3.01.0300", "PRESTADOR TESTE", 1), (EMPRESA_DEMO, "165", "2.1.3.01", "FORNECEDORES", 0)])
    con.close()
    # Razão de outra empresa é recusado
    with pytest.raises(ns.ErroNF, match="outra empresa"):
        ns.ler_razao(EMPRESA_DEMO, "Razão.xlsx", razao_xlsx("11.111.111/0001-11"), tmp_path)
    tok = csrf(admin, "/contabil/nf")
    lid = int(admin.post("/contabil/nf", data={"csrf": tok, "empresa": EMPRESA_DEMO, "competencia": "2026-10"})
              .headers["Location"].rsplit("/", 1)[1])
    tok = csrf(admin, f"/contabil/nf/{lid}")
    r = admin.post(f"/contabil/nf/{lid}/razao", content_type="multipart/form-data",
                   data={"csrf": tok, "razao": (io.BytesIO(razao_xlsx()), "Razão.xlsx")})
    html = admin.get(r.headers["Location"]).get_data(as_text=True)
    assert "Razão importado" in html and "Razão carregado: 3 lançamentos" in html
    # reenviar não duplica
    admin.post(f"/contabil/nf/{lid}/razao", content_type="multipart/form-data",
               data={"csrf": tok, "razao": (io.BytesIO(razao_xlsx()), "Razão.xlsx")})
    assert consulta(app, "SELECT COUNT(*) n FROM lancamentos_contabeis WHERE cnpj = ?", EMPRESA_DEMO)[0]["n"] == 3
    # linha lida com nome de MEI (CNPJ na frente), sem bruto e com líquido; contas vazias
    admin.post(f"/contabil/nf/{lid}/linha", data={"csrf": tok})
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE nf_linhas SET fornecedor = '12.345.678 PRESTADOR TESTE', documento = '12345678000195', "
                "emissao = '2026-10-10', liquido_doc = 5000, origem = 'PDF', proc = 'PRONTA', texto = 'sem valores' "
                "WHERE lote_id = ?", (lid,))
    # outra linha já com conta digitada pela pessoa: não é tocada
    con.execute("INSERT INTO nf_linhas (lote_id, origem, proc, fornecedor, bruto, conta_debito, conta_credito, criado_em) "
                "VALUES (?, 'MANUAL', 'PRONTA', '12.345.678 PRESTADOR TESTE', 900, '11', '20', '2026-11-27 08:00:00')",
                (lid,))
    con.close()
    admin.post(f"/contabil/nf/{lid}/completar", data={"csrf": tok})
    ls = consulta(app, "SELECT * FROM nf_linhas WHERE lote_id = ? AND excluida = 0 ORDER BY id", lid)
    a, b = ls
    assert (a["bruto"], a["bruto_liquido"], a["conta_credito"], a["conta_debito"]) == (5000, 1, "20", "10")
    assert "2 de 3" in a["sugestao_debito"] and "11 (1)" in a["sugestao_debito"]     # mais usada; alternativa listada
    assert "valor bruto = líquido" in a["conferir"]
    assert (b["bruto"], b["conta_debito"], b["conta_credito"]) == (900, "11", "20")    # nada sobrescrito
    html = admin.get(f"/contabil/nf/{lid}").get_data(as_text=True)
    assert "Valor líquido utilizado (bruto não informado)" in html
    # salvar sem mudar o valor mantém o aviso; trocar o valor tira
    tok = csrf(admin, f"/contabil/nf/{lid}")
    campos = {"csrf": tok}
    for r in ls:
        i = r["id"]
        campos.update({f"numero_{i}": "1", f"emissao_{i}": "2026-10-10", f"fornecedor_{i}": r["fornecedor"],
                       f"documento_{i}": r["documento"] or "", f"bruto_{i}": f"{r['bruto'] / 100:.2f}".replace(".", ","),
                       f"conta_debito_{i}": r["conta_debito"], f"conta_credito_{i}": r["conta_credito"],
                       f"complemento_{i}": "NF"})
    admin.post(f"/contabil/nf/{lid}/salvar", data=campos)
    assert consulta(app, "SELECT bruto_liquido FROM nf_linhas WHERE id = ?", a["id"])[0]["bruto_liquido"] == 1
    campos[f"bruto_{a['id']}"] = "55,00"
    admin.post(f"/contabil/nf/{lid}/salvar", data=campos)
    assert consulta(app, "SELECT bruto_liquido FROM nf_linhas WHERE id = ?", a["id"])[0]["bruto_liquido"] == 0


def test_razao_pela_ficha_da_empresa(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("UPDATE empresas SET setor_contabil = 1 WHERE cnpj = ?", (EMPRESA_DEMO,))
    con.close()
    html = admin.get(f"/empresas/{EMPRESA_DEMO}").get_data(as_text=True)
    assert 'id="razao"' in html and "não carregado: a NF de Serviços não sugere" in html
    tok = csrf(admin, f"/empresas/{EMPRESA_DEMO}")
    r = admin.post(f"/empresas/{EMPRESA_DEMO}/razao", content_type="multipart/form-data",
                   data={"csrf": tok, "razao": (io.BytesIO(razao_xlsx()), "Razão.xlsx")})
    assert r.headers["Location"].endswith(f"/empresas/{EMPRESA_DEMO}#razao")
    html = admin.get(f"/empresas/{EMPRESA_DEMO}").get_data(as_text=True)
    assert "Razão importado" in html and "3 lançamentos de 05/08/2026 a 05/10/2026" in html
    # Razão de outra empresa: recusado
    r = admin.post(f"/empresas/{EMPRESA_DEMO}/razao", content_type="multipart/form-data",
                   data={"csrf": tok, "razao": (io.BytesIO(razao_xlsx("11.111.111/0001-11")), "Razão.xlsx")})
    assert "outra empresa" in admin.get(r.headers["Location"].split("#")[0]).get_data(as_text=True)
    # quem não vê o Contábil não importa
    fis = colaborador_logado(app, admin, "Fabio Fiscal", "fabio", "FISCAL")
    assert fis.post(f"/empresas/{EMPRESA_DEMO}/razao", data={"csrf": csrf(fis, "/tarefas")}).status_code == 403
