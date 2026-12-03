"""Dados inteiramente fictícios: precisão, cobertura, situações, limites e isolamento HTTP."""
import io
import json
import pathlib
import sys

import pytest
from docx import Document
from docx.enum.section import WD_ORIENT
from openpyxl import Workbook, load_workbook

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import confronto_nfe as n
from sistema_web import confronto_nfe_word as word, db, participantes_nfe
from test_sistema_web import ctx, admin_logado, colaborador_logado, entrar  # noqa: F401

CNPJ = '12345678000199'
KEY = '31261112345678000199550010000000011000000001'
KEY2 = KEY[:-1] + '2'
CONFIG = dict(base='busca', status='baixadas', operacao='Entrada', mapa={'chave': 0, 'valor': 1, 'emissao': 2}, cabecalho=1)


def csv_bytes(key=KEY, valor='100,00', date='02/11/2026'):
    return f'Chave da NF-e;Valor;Emissão\n{key};{valor};{date}\n'.encode('cp1252')


def sped(key=KEY, sit='00', op='0', valor='100,00', movimento='02112026', company=CNPJ):
    return (f'|0000|020|0|01112026|30112026|EMPRESA TESTE|{company}||MG|1|1||A|1|\n'
            f'|C100|{op}|0|P|55|{sit}|1|1|{key}|02112026|{movimento}|{valor}||||{valor}||||||||||\n'
            f'|C190|000|1102|0|{valor}|0|0|0|0|0|0||\n').encode()


def resultado(busca=None, escrita=None, configs=None):
    return n.executar([('busca.csv', busca or csv_bytes()), ('sped.txt', escrita or sped())],
                      configs or [CONFIG, {'base': 'escrita'}], '2026-11', CNPJ)


def test_conferencia_direta_com_relatorio_original(ctx):
    app, _ = ctx
    cliente = admin_logado(app)
    with cliente.session_transaction() as sessao:
        token = sessao['csrf']
    csv = (f'Relatório;Histórico de Notas - Busca NF-e\nEmpresa;TESTE\nCNPJ;{CNPJ}\nModelo;NF-e\n'
           'Listagem;NF-e > Entradas > NF-es Baixadas\nPeríodo de emissão;01/11/2026 a 30/11/2026\n'
           'Data de geração;02/12/2026 13:48:51\nTotal de registros;1\n'
           f'Chave da NF-e;Data de Emissão;Data Download\n{KEY[:2]}-{KEY[2:]};02/11/2026;03/11/2026\n')
    txt = sped() + sped(key=KEY2, op='1').splitlines(keepends=True)[1] + b'|9999|4|\n'

    def conferir(conteudo, destino='executar'):
        return cliente.post(f'/fiscal/confronto/{destino}', data={
            'csrf': token, 'modo': 'automatico',
            'arquivos': [(io.BytesIO(csv.encode('cp1252')), 'busca.csv'), (io.BytesIO(conteudo), 'sped.txt')],
        })

    resposta = conferir(txt)
    assert resposta.status_code == 200
    r = resposta.get_json()
    assert r['operacao'] == 'Entrada' and r['competencia'] == '2026-11'
    assert not r['avisos']
    assert r['resumo']['por_operacao']['Entrada'] == dict(busca=0, sped=0, bateu=1)
    doc = Document(io.BytesIO(conferir(txt, 'word').data))
    assert 'Empresa  EMPRESA TESTE' in doc.paragraphs[1].text
    assert '01/11/2026 a 30/11/2026' in doc.paragraphs[2].text
    assert doc.tables[0].cell(2, 0).text == 'Saídas (fora do escopo)'
    assert any('fechou sem pendências' in p.text for p in doc.paragraphs)
    assert len(doc.tables) == 1
    invertida = conferir(sped(op='1') + b'|9999|4|\n').get_json()
    assert invertida['resultados'][0]['status'] == 'Bateu'
    assert conferir(txt.replace(CNPJ.encode(), b'99999999000199', 1)).status_code == 400
    assert conferir(txt.replace(b'30112026', b'29112026', 1)).status_code == 400
    assert conferir(txt.rsplit(b'|9999|', 1)[0]).status_code == 400


def test_chave_texto_mascara_sem_perda_de_digitos():
    assert len(KEY) == 44
    assert n.chave(KEY[:2] + '-' + KEY[2:6] + '/' + KEY[6:]) == KEY
    for v in (int(KEY), float(KEY), KEY+'0', KEY[:-1], '3.1261112345678E+43', 'abc'+KEY, ''):
        with pytest.raises(n.ErroConfronto):
            n.chave(v)


def test_mesma_chave_bate_com_campos_diferentes():
    r = resultado(busca=csv_bytes(date='03/11/2026'), escrita=sped(op='1', sit='02', valor='99,99'))
    assert r['resumo']['total'] == 1
    linha = r['resultados'][0]
    assert linha['status'] == 'Bateu' and linha['grupo'] == 'bateu'
    assert linha['valor_busca'] == '100.00' and linha['valor_escrita'] == '99.99'
    assert linha['emissao'] == '2026-11-03' and linha['emissao_sped'] == '2026-11-02'
    assert 'alertas' not in linha and 'motivos' not in linha


def test_duplicatas_e_sobreposicao_de_categorias():
    files = [('b.csv', csv_bytes()), ('p.csv', csv_bytes()), ('s.txt', sped()), ('s2.txt', sped(valor='200,00'))]
    configs = [CONFIG, dict(CONFIG, status='boxe'), {'base': 'escrita'}, {'base': 'escrita'}]
    r = n.executar(files, configs, '2026-11', CNPJ)
    assert r['resumo']['total'] == 1 and r['resultados'][0]['status'] == 'Bateu'


def test_csv_com_encodings_e_chave_invalida():
    assert n.tabela(csv_bytes(), 'a.csv', {})[0][2] == 'Emissão'
    assert n.tabela(csv_bytes().decode('cp1252').encode('utf-8-sig'), 'a.csv', {})[0][2] == 'Emissão'
    r = resultado(busca=csv_bytes('3.12E+43'))
    assert r['resumo']['invalidas'] == 1 and 'provisórios' in ' '.join(r['avisos'])


def test_mapeamento_configuravel_planilha_e_celula_numerica_rejeitada():
    w = Workbook(); s = w.active; s.title = 'Dados'
    s.append(['Título']); s.append(['Montante', 'Documento', 'Data', 'Op', 'Situação', 'Movimento'])
    s.append([100, KEY, '02/11/2026', 'Entrada', '00', '02/11/2026'])
    b = io.BytesIO(); w.save(b)
    cfg = dict(base='escrita', folha='Dados', cabecalho=2, mapa={'chave':1,'valor':0,'emissao':2,'operacao':3,'situacao':4,'movimento':5})
    r = n.executar(
        [('b.csv',csv_bytes()),('rel.xlsx',b.getvalue())],[CONFIG,cfg],'2026-11',CNPJ)
    assert r['resultados'][0]['status'] == 'Bateu'
    s.cell(3, 2, int(KEY)); b = io.BytesIO(); w.save(b)
    r, erros, _ = n.ler(b.getvalue(),'rel.xlsx',cfg,CNPJ)
    assert not r and erros
    with pytest.raises(n.ErroConfronto):
        n.ler(csv_bytes(),'b.csv',dict(CONFIG,mapa={'chave':30}),CNPJ)


def test_sped_identidade_escopo_e_status_sem_chave():
    with pytest.raises(n.ErroConfronto):
        resultado(escrita=sped(company='99999999000199'))
    with pytest.raises(n.ErroConfronto):
        resultado(escrita=b'|C100|0|')
    r = resultado(escrita=sped(key='',sit='05'))
    assert r['resumo']['invalidas'] == 1  # não inferir a chave por número/série
    r = resultado(escrita=sped().replace(b'|55|',b'|65|'))
    assert r['resultados'][0]['status'] == 'Bateu'


def test_valores_datas_invalidos_nao_viram_zero():
    for v in ('abc','NaN','Infinity','1,234','-1,00','1.23,45'):
        with pytest.raises(n.ErroConfronto): n.valor(v)
    assert n.valor('') is None and n.valor('0') == '0.00'
    assert n.valor('1.234,56') == '1234.56' and n.valor('1234.56','.') == '1234.56'
    with pytest.raises(n.ErroConfronto): n.data('31/11/2026')
    r = resultado(busca=csv_bytes(date='31/11/2026'))
    assert r['resultados'][0]['status'] == 'Bateu' and r['resultados'][0]['emissao'] == ''


def test_tres_status_e_planilha_com_totais():
    falta_sped = KEY[:-1] + '3'
    falta_busca = KEY[:-1] + '4'
    arquivos = [('baixadas.csv', csv_bytes() + csv_bytes(KEY2).splitlines(keepends=True)[1]),
                ('pendentes.csv', csv_bytes(falta_sped)),
                ('sped.txt', sped() + b''.join(sped(KEY2, valor='99,99').splitlines(keepends=True)[1:])
                 + b''.join(sped(falta_busca, op='1').splitlines(keepends=True)[1:]))]
    r = n.executar(arquivos, [CONFIG, dict(CONFIG, status='boxe'), {'base': 'escrita'}], '2026-11', CNPJ)
    assert {linha['chave']: linha['grupo'] for linha in r['resultados']} == {
        KEY: 'bateu', KEY2: 'bateu', falta_sped: 'busca', falta_busca: 'sped'}
    assert r['resumo']['por_operacao']['Saída']['sped'] == 1
    wb = load_workbook(io.BytesIO(n.excel(r)))
    assert {linha[1] for linha in list(wb['Todas'].values)[1:]} == {KEY, KEY2, falta_sped, falta_busca}
    for aba, chave in [('Só no Busca NF-e', falta_sped), ('Só no SPED', falta_busca)]:
        assert wb[aba]['B2'].value == chave and wb[aba].max_row == 2


def test_valor_externo_xml_e_xml_invalido():
    csv = csv_bytes(valor='')
    xml = (f'<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe Id="NFe{KEY}">'
           '<total><ICMSTot><vNF>100.00</vNF></ICMSTot></total></infNFe></NFe>').encode()
    arquivos = [('busca.csv', csv), ('sped.txt', sped())]
    configs = [CONFIG, {'base': 'escrita'}]
    r = n.executar(arquivos, configs, '2026-11', CNPJ, anexos=[('nota.xml', xml)])
    assert r['resultados'][0]['status'] == 'Bateu'
    r = n.executar(arquivos, configs, '2026-11', CNPJ,
                   anexos=[('nota.xml', xml.replace(b'100.00', b'100.01')), ('invalido.xml', b'<!DOCTYPE NFe><NFe/>')])
    assert r['resultados'][0]['status'] == 'Bateu' and r['resumo']['invalidas'] == 1


def test_excel_chaves_completas_sem_diagnosticos_e_sem_formulas():
    r = resultado(escrita=sped(valor='200,00'))
    r['resultados'][0]['numero'] = '=HYPERLINK("malicioso")'
    w = load_workbook(io.BytesIO(n.excel(r)))
    assert w.sheetnames == ['Resumo', 'Todas', 'Só no Busca NF-e', 'Só no SPED']
    s = w['Todas']
    assert s.cell(2,2).value == KEY and s.cell(2,2).data_type == 's'
    assert s.cell(2,3).data_type == 's' and s.cell(2,3).value.startswith('=')
    assert s.cell(2,4).value == 'Bateu'
    assert 'Diagnóstico' not in [cell.value for cell in s[1]]


def test_participante_0150_e_fallback_no_excel():
    falta_sped = KEY[:6] + '11222333000181' + KEY[20:]
    falta_busca = KEY[:-1] + '4'
    saida_sem_sped = KEY[:-1] + '5'
    cab, c100, c190 = sped().splitlines(keepends=True)
    txt = (cab + b'|0150|P|Fornecedor SPED|1058|12345678000199|||||||\n'
           + b'|0150|OUTRO|Fornecedor sem C100|1058|11.222.333/0001-81|||||||\n'
           + c100 + c190
           + b''.join(sped(KEY2, valor='99,99').splitlines(keepends=True)[1:])
           + b'|0150|CLI|Cliente CPF|1058||111.444.777-35||||||\n'
           + b''.join(sped(falta_busca, op='1').splitlines(keepends=True)[1:]).replace(b'|0|P|55|', b'|0|CLI|55|'))
    arquivos = [('baixadas.csv', csv_bytes() + csv_bytes(KEY2).splitlines(keepends=True)[1]
                                 + csv_bytes(falta_sped).splitlines(keepends=True)[1]),
                ('saidas.csv', csv_bytes(saida_sem_sped)), ('sped.txt', txt)]
    r = n.executar(arquivos, [CONFIG, dict(CONFIG, operacao='Saída'), {'base': 'escrita'}], '2026-11', CNPJ)
    por_chave = {linha['chave']: linha for linha in r['resultados']}
    assert por_chave[KEY]['participante'] == por_chave[KEY2]['participante'] == 'Fornecedor SPED'
    assert por_chave[falta_sped]['participante'] == 'Fornecedor sem C100'
    assert por_chave[falta_sped]['documento_formatado'] == '11.222.333/0001-81'
    assert por_chave[falta_busca]['participante'] == 'Cliente CPF'
    assert por_chave[falta_busca]['documento_formatado'] == '111.444.777-35'
    assert 'destinatário não informado' in por_chave[saida_sem_sped]['referencia_participante']
    wb = load_workbook(io.BytesIO(n.excel(r)))
    for aba, participante in [('Só no Busca NF-e', 'Fornecedor sem C100'), ('Só no SPED', 'Cliente CPF'), ('Todas', 'Fornecedor SPED')]:
        linhas = list(wb[aba].values)
        assert 'CNPJ' in linhas[0]
        assert participante in {linha[linhas[0].index('Fornecedor / Participante')] for linha in linhas[1:]}


def test_fallback_cadastro_local_no_http(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    con = db.conectar(app.config['CAMINHO_DB'])
    try:
        con.execute("INSERT INTO empresas(cnpj,nome) VALUES(?,?)", (CNPJ + '#99', 'Cadastro local teste'))
        con.commit()
    finally:
        con.close()
    r = post(admin).get_json()
    assert r['resultados'][0]['participante'] == 'Cadastro local teste'
    assert r['resultados'][0]['documento_formatado'] == '12.345.678/0001-99'


def test_consulta_publica_em_cache_e_fallback_sem_nome():
    consultados = []

    def simular(doc):
        consultados.append(doc)
        if doc == '11222333000181':
            return 'Nome da consulta pública'
        raise OSError('serviço indisponível')

    cache = participantes_nfe.CacheCnpj(simular)
    chave_publica = KEY[:6] + '11222333000181' + KEY[20:]
    chave_sem_nome = KEY[:6] + '12345678000195' + KEY[20:]
    busca = csv_bytes(chave_publica) + csv_bytes(chave_sem_nome).splitlines(keepends=True)[1]
    for _ in range(2):
        r = n.executar([('busca.csv', busca), ('sped.txt', sped())], [CONFIG, {'base': 'escrita'}],
                       '2026-11', CNPJ, buscar_publico=cache.buscar)
        linhas = {linha['chave']: linha for linha in r['resultados']}
        assert linhas[chave_publica]['participante'] == 'Nome da consulta pública'
        assert linhas[chave_sem_nome]['participante'] == 'Nome não localizado'
        assert linhas[chave_sem_nome]['documento_formatado'] == '12.345.678/0001-95'
    assert sorted(consultados) == ['11222333000181', '12345678000195']
    assert not cache.buscar({'11144477735'})


def test_limites_de_upload_e_expansao(monkeypatch):
    monkeypatch.setattr(n,'MAX_ARQUIVO',10)
    with pytest.raises(n.ErroConfronto): resultado()
    monkeypatch.setattr(n,'MAX_ARQUIVO',10*1024*1024)
    with pytest.raises(n.ErroConfronto): n.executar([], [], '2026-11', CNPJ)
    with pytest.raises(n.ErroConfronto): n.tabela(b'no zip','r.xlsx',{})
    with pytest.raises(n.ErroConfronto): n.tabela(b'a;b','a.exe',{})


def test_linhas_invalidas_ficam_no_resumo_do_excel():
    r = resultado(busca=csv_bytes('1E+43'))
    w = load_workbook(io.BytesIO(n.excel(r)))
    linha = next(row for row in w['Resumo'].values if row[0] == 'busca.csv')
    assert linha[1] == '2' and 'Chave' in linha[2]


def post(c, path='/fiscal/confronto/executar', **extra):
    with c.session_transaction() as s: token=s['csrf']
    dados=dict(csrf=token,cnpj=CNPJ,competencia='2026-11',configs=json.dumps([CONFIG,{'base':'escrita'}]),
               arquivos=[(io.BytesIO(csv_bytes()),'b.csv'),(io.BytesIO(sped()),'s.txt')])
    dados.update(extra)
    return c.post(path,data=dados)


def test_http_permissoes_csrf_exportacao_e_sessoes(ctx):
    app,_ = ctx
    admin=admin_logado(app)
    html=admin.get('/fiscal/calculos?aba=confronto').get_data(as_text=True)
    assert 'id="calc-confronto"' in html and 'confronto_nfe.js' in html
    assert post(admin).get_json()['resumo']['por_operacao']['Entrada']['bateu'] == 1
    assert post(admin,csrf='').status_code == 400
    assert post(admin,'/fiscal/confronto/excel').status_code == 200
    fiscal=colaborador_logado(app,admin,'Fiscal Teste','fisteste','FISCAL')
    outro=colaborador_logado(app,admin,'DP Teste','dpteste','DP')
    assert post(fiscal).status_code == 200
    assert post(outro).status_code == 403
    assert 'Gerar Correção (Word)' in html
    rota_word = '/fiscal/confronto/word'
    assert post(fiscal, rota_word).status_code == 200
    assert post(fiscal, rota_word, csrf='').status_code == 400
    assert post(outro, rota_word).status_code == 403
    for c in (admin,fiscal):
        with c.session_transaction() as s:
            assert not any(k in s for k in ('resultados','arquivos','cnpj'))
    # Outro navegador do mesmo usuário não tem acesso a confronto anterior.
    segundo=app.test_client(); entrar(segundo)
    assert post(segundo,arquivos=[],configs='[]').status_code == 400
    assert post(segundo, rota_word, arquivos=[], configs='[]').status_code == 400
    assert segundo.get('/fiscal/confronto/executar').status_code == 405
    assert post(segundo,competencia='2026-13').status_code == 400
    assert post(segundo,configs='[1, 2]').status_code == 400


def test_http_previa_e_limite_antes_do_multipart(ctx):
    app,_=ctx; c=admin_logado(app)
    with c.session_transaction() as s: token=s['csrf']
    r=c.post('/fiscal/confronto/previa',data={'csrf':token,'arquivo':(io.BytesIO(csv_bytes()),'b.csv'),'config':'{}'})
    assert r.status_code == 200 and r.get_json()['colunas'][0] == 'Chave da NF-e'
    assert c.post('/fiscal/confronto/previa',data={'csrf':token,'config':'[]'}).status_code == 400
    r=c.post('/fiscal/confronto/previa',data=b'x'*(n.MAX_TOTAL+1024*1024+1),content_type='application/octet-stream')
    assert r.status_code == 413
    r = c.post('/fiscal/confronto/word', data=b'x'*(n.MAX_TOTAL+1024*1024+1), content_type='application/octet-stream')
    assert r.status_code == 413


def test_word_pendencias_por_operacao_e_identificacao(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    chave_saida = KEY[:-1] + '3'
    chave_bateu = KEY[:-1] + '4'
    escriturado = sped(key=KEY2, op='1', valor='1.234,50', movimento='05112026')
    escriturado += sped(key=chave_bateu).splitlines(keepends=True)[1]
    escriturado += f'|0150|P|FORNECEDOR TESTE|1058|{CNPJ}|||||||||\n'.encode()
    escriturado = escriturado.replace(b'EMPRESA TESTE', 'Empresa / Açúcar & Cia'.encode())
    arquivos = [(io.BytesIO(csv_bytes() + csv_bytes(chave_bateu).splitlines(keepends=True)[1]), 'entrada.csv'),
                (io.BytesIO(csv_bytes(chave_saida)), 'saida.csv'), (io.BytesIO(escriturado), 'sped.txt')]
    configs = [CONFIG, dict(CONFIG, operacao='Saída'), {'base': 'escrita'}]
    resposta = post(admin, '/fiscal/confronto/word', arquivos=arquivos, configs=json.dumps(configs))
    assert resposta.status_code == 200 and resposta.mimetype == word.MIMETYPE
    assert 'Correcao_NFe_Empresa_Acucar_Cia_2026-11.docx' in resposta.headers['Content-Disposition']
    assert resposta.cache_control.no_store and resposta.cache_control.private
    doc = Document(io.BytesIO(resposta.data))
    assert doc.sections[0].orientation == WD_ORIENT.LANDSCAPE
    assert 'Empresa / Açúcar & Cia' in doc.paragraphs[1].text
    titulos = [p.text for p in doc.paragraphs if p.style.name.startswith('Heading')]
    assert titulos == ['Resumo do batimento', 'Quadro diagnóstico por causa', 'Cobertura dos arquivos',
                       'Seção 1 — Correções de Entradas',
                       'Notas faltando no SPED (Só no Busca NF-e)', 'Seção 2 — Correções de Saídas',
                       'Notas faltando no SPED (Só no Busca NF-e)', 'Notas constantes apenas no SPED (Só no SPED)']
    assert [c.text for c in doc.tables[0].rows[1].cells] == ['Entradas', '2', '1', '1', '0']
    assert [c.text for c in doc.tables[0].rows[2].cells] == ['Saídas', '2', '0', '1', '1']
    assert [c.text for c in doc.tables[1].rows[0].cells] == [
        'Operação / resultado', 'Natureza', 'Motivo identificado', 'O que fazer', 'Notas']
    assert len(doc.tables[1].rows) == 4  # própria nas entradas; omissão e chave inválida nas saídas
    assert [c.text for c in doc.tables[2].rows[1].cells] == [
        'FORNECEDOR TESTE', '12.345.678/0001-99', '1 / 001', '02/11/2026',
        'NF-e emitida pela própria empresa', KEY]  # a chave fictícia tem o CNPJ da empresa
    assert 'Destinatário não informado' in doc.tables[3].cell(1, 0).text
    assert [c.text for c in doc.tables[4].rows[1].cells] == [
        'FORNECEDOR TESTE', '12.345.678/0001-99', '1 / 001', '02/11/2026\n05/11/2026', 'R$ 1.234,50',
        'Chave com dígito verificador inválido', KEY2]
    for tabela in doc.tables:
        assert tabela.rows[0]._tr.xpath('./w:trPr/w:tblHeader')
    assert doc.tables[4].cell(1, 6)._tc.xpath('./w:tcPr/w:noWrap')


def test_word_usa_identificacao_do_busca_sem_sped_e_registra_invalidas():
    busca = (f'Empresa;100 - Empresa Exportada\nCNPJ;{CNPJ}\n'
             'Período de emissão;02/11/2026 a 29/11/2026\n').encode('cp1252') + csv_bytes()
    config_escrita = dict(CONFIG, base='escrita')
    resultado = n.executar([('busca.csv', busca), ('escrita.csv', csv_bytes() + b'invalida;;\n')],
                           [dict(CONFIG, cabecalho=4), config_escrita], '2026-11', CNPJ)
    conteudo, nome = word.gerar(resultado)
    assert nome == 'Correcao_NFe_Empresa_Exportada_2026-11.docx'
    texto = '\n'.join(p.text for p in Document(conteudo).paragraphs)
    assert 'Empresa  Empresa Exportada' in texto
    assert '02/11/2026 a 29/11/2026' in texto
    assert 'Revise as linhas inválidas antes de concluir' in texto
    assert 'fechou sem pendências' not in texto


# --- Motivo identificado (02/12/2026): chaves fictícias com DV válido ---
from sistema_web import diagnostico_nfe as dg  # noqa: E402

EMPRESA = '07000000000100'
FORN = '11222333000181'


def chave_valida(emitente=FORN, aamm='2611', serie=1, numero=1):
    base = f'31{aamm}{emitente}55{serie:03d}{numero:09d}1{numero:08d}'
    return base + dg.dv_chave(base)


def csv_original(linhas, op='Entradas', listagem='NF-es Baixadas', empresa=EMPRESA):
    corpo = ''.join(f'{k};{d};{d}\n' for k, d in linhas)
    return (f'Relatório;Histórico de notas - Busca NF-e\nEmpresa;1 - TESTE\nCNPJ;{empresa}\nModelo;NF-e\n'
            f'Listagem;NF-e > {op} > {listagem}\nPeríodo de emissão;01/11/2026 a 30/11/2026\n'
            f'Total de registros;{len(linhas)}\nChave da NF-e;Data de Emissão;Data Download\n{corpo}').encode('cp1252')


def sped_original(c100s, participantes=()):
    linhas = [f'|0000|020|0|01112026|30112026|TESTE|{EMPRESA}||MG|1|1||A|1|']
    linhas += [f'|0150|{cod}|{nome}|1058|{cnpj}|{cpf}|||||||' for cod, nome, cnpj, cpf in participantes]
    linhas.append('|C001|0|')
    for k, op, emit, sit, dt_doc, dt_es, part in c100s:
        linhas.append(f'|C100|{op}|{emit}|{part}|55|{sit}|1|1|{k}|{dt_doc}|{dt_es}|10,00||||10,00||||||||||')
    linhas.append(f'|9999|{len(linhas) + 1}|')
    return ('\r\n'.join(linhas) + '\r\n').encode('cp1252')


def por_chave(r):
    return {x['chave']: x for x in r['resultados']}


def test_dv_da_chave():
    k = chave_valida()
    assert len(k) == 44 and dg.dv_chave(k[:43]) == k[43]
    # Chave publicada no Manual de Orientação do Contribuinte (exemplo de cálculo do DV = 5).
    assert dg.dv_chave('5206043300991100250655012000000780026730161') == '5'


def test_motivos_so_no_sped_e_so_no_busca():
    bate = chave_valida(numero=1)
    outubro = chave_valida(aamm='2610', numero=2)
    propria = chave_valida(emitente=EMPRESA, numero=3)
    avulsa = chave_valida(emitente='16907746000113', serie=890, numero=4)
    ausente = chave_valida(numero=5)
    cancelada = chave_valida(numero=6)
    fim_mes = chave_valida(numero=7)
    meio_mes = chave_valida(numero=8)
    digitada = chave_valida(numero=9)  # a do Busca
    errada = chave_valida(numero=9, serie=2)  # mesma NF 9 do mesmo emitente, outra chave
    certa10 = chave_valida(numero=10)
    dv_ruim = certa10[:-1] + str((int(certa10[-1]) + 1) % 10)
    busca = csv_original([(bate, '02/11/2026'), (fim_mes, '28/11/2026'), (meio_mes, '05/11/2026'),
                          (digitada, '10/11/2026')])
    sped_ = sped_original([
        (bate, 0, 1, '00', '02112026', '03112026', 'F'),
        (outubro, 0, 1, '00', '30102026', '04112026', 'F'),
        (propria, 0, 0, '00', '06112026', '06112026', 'F'),
        (avulsa, 0, 1, '00', '05112026', '12112026', 'P'),
        (ausente, 0, 1, '00', '03112026', '05112026', 'F'),
        (cancelada, 0, 1, '02', '', '', ''),
        (errada, 0, 1, '00', '10112026', '11112026', 'F'),
        (dv_ruim, 0, 1, '00', '10112026', '11112026', 'F'),
    ], participantes=[('F', 'FORNECEDOR', FORN, ''), ('P', 'PRODUTOR RURAL', '', '12345678909')])
    r = n.executar_automatico([('busca.csv', busca), ('sped.txt', sped_)])
    nota = por_chave(r)
    m = {k: v['motivo_codigo'] for k, v in nota.items()}
    assert m[bate] == ''
    assert m[outubro] == 'competencia_anterior'
    assert nota[outubro]['motivo'] == 'Emitida em 10/2026 com entrada em 11/2026'
    assert nota[outubro]['natureza'] == 'esperado'
    assert m[propria] == 'emissao_propria' and nota[propria]['natureza'] == 'esperado'
    assert m[avulsa] == 'avulsa' and 'PRODUTOR RURAL (CPF 12345678909)' in nota[avulsa]['explicacao']
    assert m[ausente] == 'ausente_busca' and nota[ausente]['natureza'] == 'acao'
    assert m[cancelada] == 'situacao_especial' and 'COD_SIT 02' in nota[cancelada]['motivo']
    assert m[fim_mes] == 'fim_do_mes' and 'Provável entrada em 12/2026' in nota[fim_mes]['motivo']
    assert m[meio_mes] == 'omissao'
    assert m[digitada] == 'chave_divergente' and m[errada] == 'chave_divergente'
    assert errada in nota[digitada]['explicacao']
    assert m[dv_ruim] == 'dv_invalido'
    assert sum(q['quantidade'] for q in r['resumo']['quadro']) == 10
    assert all(q['orientacao'] for q in r['resumo']['quadro'])


def test_csv_de_saidas_confirma_emissao_propria_e_nao_entra_na_contagem():
    bate = chave_valida(numero=1)
    propria = chave_valida(emitente=EMPRESA, numero=3)
    busca = csv_original([(bate, '02/11/2026')])
    saidas = csv_original([(propria, '06/11/2026')], op='Saídas')
    sped_ = sped_original([(bate, 0, 1, '00', '02112026', '02112026', ''),
                           (propria, 0, 0, '00', '06112026', '06112026', '')])
    r = n.executar_automatico([('busca.csv', busca), ('sped.txt', sped_), ('saidas.csv', saidas)])
    assert r['resumo']['por_operacao']['Entrada'] == dict(busca=0, sped=1, bateu=1)
    assert r['resumo']['por_operacao']['Saída'] == dict(busca=0, sped=0, bateu=0)
    assert 'Confirmado: consta no Busca NF-e em Saídas > NF-es Baixadas' in por_chave(r)[propria]['explicacao']
    # CSV complementar da mesma operação entra no cruzamento com a categoria: XML pendente.
    pendente = chave_valida(numero=20)
    aguardando = csv_original([(pendente, '04/11/2026')], listagem='Aguardando download')
    r = n.executar_automatico([('busca.csv', busca), ('sped.txt', sped_), ('aguardando.csv', aguardando)])
    assert por_chave(r)[pendente]['motivo_codigo'] == 'xml_pendente'
    outra = csv_original([(pendente, '04/11/2026')], empresa='99999999000199')
    with pytest.raises(n.ErroConfronto):
        n.executar_automatico([('busca.csv', busca), ('sped.txt', sped_), ('outra.csv', outra)])


def test_bateu_com_ressalva_operacao_duplicidade_e_entrada_propria_em_saidas():
    dup = chave_valida(numero=1)
    trocada = chave_valida(numero=2)
    busca = csv_original([(dup, '02/11/2026'), (trocada, '02/11/2026')])
    sped_ = sped_original([(dup, 0, 1, '00', '02112026', '02112026', ''),
                           (dup, 0, 1, '00', '02112026', '02112026', ''),
                           (trocada, 1, 1, '00', '02112026', '02112026', '')])
    r = n.executar_automatico([('b.csv', busca), ('s.txt', sped_)])
    m = {k: v['motivo_codigo'] for k, v in por_chave(r).items()}
    assert m[dup] == 'duplicidade' and m[trocada] == 'operacao_trocada'
    propria = chave_valida(emitente=EMPRESA, numero=3)
    saidas = csv_original([(propria, '06/11/2026')], op='Saídas')
    r = n.executar_automatico([('s.csv', saidas),
                               ('s.txt', sped_original([(propria, 0, 0, '00', '06112026', '06112026', '')]))])
    assert por_chave(r)[propria]['motivo_codigo'] == 'entrada_propria_em_saidas'
    assert por_chave(r)[propria]['natureza'] == 'esperado'


def test_chave_com_bom_apostrofo_e_prefixo():
    k = chave_valida()
    assert n.chave('﻿' + k) == k
    assert n.chave("'" + k) == k
    assert n.chave('="' + k + '"') == k
    assert n.chave('NFe' + k) == k
    assert n.chave(k[:2] + '​' + k[2:]) == k


def test_excel_e_word_trazem_motivo_e_quadro():
    propria = chave_valida(emitente=EMPRESA, numero=3)
    bate = chave_valida(numero=1)
    r = n.executar_automatico([('b.csv', csv_original([(bate, '02/11/2026')])),
                               ('s.txt', sped_original([(bate, 0, 1, '00', '02112026', '02112026', ''),
                                                        (propria, 0, 0, '00', '06112026', '06112026', '')]))])
    w = load_workbook(io.BytesIO(n.excel(r)))
    cab = [c.value for c in w['Só no SPED'][1]]
    assert {'Motivo identificado', 'Natureza', 'Motivo', 'Explicação'} <= set(cab)
    linha = [c.value for c in w['Só no SPED'][2]]
    assert linha[cab.index('Motivo')] == 'Entrada de emissão própria (IND_EMIT = 0)'
    assert any(c.value == 'Quadro diagnóstico por causa' for c in w['Resumo']['A'])
    doc = Document(word.gerar(r)[0])
    assert 'Quadro diagnóstico por causa' in [p.text for p in doc.paragraphs]
    assert doc.tables[1].rows[1].cells[1].text == 'Não é erro'
    assert doc.tables[2].rows[1].cells[5].text == 'Entrada de emissão própria (IND_EMIT = 0)'


# --- Sugestão de abordagem ao cliente (02/12/2026): só na tela, nunca no Word ---
def test_abordagem_so_com_pendencias_do_cliente():
    bate = chave_valida(numero=1)
    meio = chave_valida(numero=8)
    meio2 = chave_valida(numero=11)
    fim = chave_valida(numero=7)
    outubro = chave_valida(aamm='2610', numero=2)
    propria = chave_valida(emitente=EMPRESA, numero=3)
    avulsa_lancada = chave_valida(emitente='16907746000113', serie=890, numero=4)
    busca = csv_original([(bate, '02/11/2026'), (meio, '05/11/2026'), (meio2, '06/11/2026'), (fim, '28/11/2026')])
    sped_ = sped_original([
        (bate, 0, 1, '00', '02112026', '02112026', 'F'),
        (outubro, 0, 1, '00', '30102026', '04112026', 'F'),
        (propria, 0, 0, '00', '06112026', '06112026', 'F'),
        (avulsa_lancada, 0, 1, '00', '05112026', '12112026', 'P'),
    ], participantes=[('F', 'FORNECEDOR', FORN, ''), ('P', 'PRODUTOR RURAL', '', '12345678909')])
    r = n.executar_automatico([('busca.csv', busca), ('sped.txt', sped_)])
    a = r['abordagem']
    assert a['acionar'] and a['itens'] == 3  # 2 omissões + 1 fim do mês; outubro, própria e NFA-e lançada ficam fora
    assert a['topicos'] == ['Notas emitidas para a empresa e não lançadas', 'Notas emitidas nos últimos dias do mês']
    w = a['whatsapp']
    assert '*TESTE*' in w and '*11/2026*' in w and '2 pontos (3 notas)' in w
    assert '2 notas fiscais foram emitidas' in w and 'não constam' in w
    assert 'NF 8, 11' in w and 'relatório em anexo' in w
    assert 'C100' not in w and 'IND_EMIT' not in w and 'COD_SIT' not in w and 'PRODUTOR RURAL' not in w
    assert a['email_assunto'] == 'Conferência Fiscal 11/2026 – Pendências de NF-e | TESTE'
    assert a['email_corpo'].startswith('Prezado(a)') and 'Segue em anexo o relatório' in a['email_corpo']
    assert 'XMLs pendentes' in a['email_corpo']
    # O Word vai ao cliente: não leva nenhuma parte da sugestão de abordagem.
    texto_word = '\n'.join(p.text for p in Document(word.gerar(r)[0]).paragraphs)
    for trecho in ('abordagem', 'WhatsApp', 'Prezado', a['email_assunto'], 'Pode confirmar se essas compras'):
        assert trecho not in texto_word


def test_abordagem_sem_pendencias_do_cliente():
    bate = chave_valida(numero=1)
    outubro = chave_valida(aamm='2610', numero=2)
    r = n.executar_automatico([('b.csv', csv_original([(bate, '02/11/2026')])),
                               ('s.txt', sped_original([(bate, 0, 1, '00', '02112026', '02112026', ''),
                                                        (outubro, 0, 1, '00', '30102026', '03112026', '')]))])
    a = r['abordagem']
    assert not a['acionar'] and not a['whatsapp'] and not a['email_corpo']
    assert a['aviso'].startswith('Não há necessidade de acionar o cliente')
    assert 'não dependem de retorno do cliente' in a['aviso']
    r = n.executar_automatico([('b.csv', csv_original([(bate, '02/11/2026')])),
                               ('s.txt', sped_original([(bate, 0, 1, '00', '02112026', '02112026', '')]))])
    assert 'fechou sem diferenças' in r['abordagem']['aviso']
