"""Busca NF-e × escrita: processamento efêmero, sem alterar lançamentos.

Adaptado dos índices e situações conferidos no conciliador_sped externo;
não o importa: ele pertence a outro aplicativo e depende de arquivos locais/Tk.
Layout C100: Guia Prático EFD ICMS/IPI, campos REG..VL_DOC.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from itertools import islice
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from .calc_excel import _celula, _texto
from . import abordagem_nfe, diagnostico_nfe, participantes_nfe

MAX_ARQUIVO = 10 * 1024 * 1024
MAX_TOTAL = 30 * 1024 * 1024
MAX_LINHAS = 50000
MAX_ARQUIVOS = 16
STATUS_BUSCA = {'baixadas', 'canceladas', 'denegadas', 'inutilizadas', 'aguardando', 'boxe', 'nao_baixadas', 'enviadas'}
ATIVAS = {'00', '01', '06', '07', '08'}
CANCELADAS = {'02', '03'}
CAMPOS = ('chave', 'operacao', 'situacao', 'valor', 'emissao', 'movimento', 'numero', 'cnpj')
GRUPOS = {
    'busca': 'Só no Busca NF-e',
    'sped': 'Só no SPED',
    'bateu': 'Bateu',
}


class ErroConfronto(ValueError):
    pass


def campo_opcional(conversor, bruto, padrao=None):
    try:
        return conversor(bruto)
    except ErroConfronto:
        return padrao


def texto(conteudo):
    try:
        return conteudo.decode('utf-8-sig')
    except UnicodeDecodeError:
        try:
            return conteudo.decode('cp1252', errors='strict')
        except UnicodeDecodeError:
            return conteudo.decode('latin-1')


def normalizar_cabecalho(celula):
    sem_acentos = unicodedata.normalize('NFKD', celula).encode('ascii', 'ignore').decode('ascii')
    return ' '.join(re.findall(r'[a-z0-9]+', sem_acentos.lower()))


def identificar_busca(metadados, cnpj):
    if re.sub(r'[^0-9]', '', metadados.get('cnpj', '')) != cnpj:
        return None
    nome = participantes_nfe.nome_limpo(metadados.get('empresa', ''))
    nome = re.sub(r'^\d+\s+-\s+', '', nome)
    datas = re.findall(r'\d{2}/\d{2}/\d{4}', metadados.get('periodo de emissao', ''))
    if len(datas) == 2:
        inicio, fim = (campo_opcional(data, d, '') for d in datas)
        if inicio and fim and inicio <= fim:
            return nome, inicio, fim
    return nome, '', ''


def chave(v):
    # Nunca recuperar uma chave que o Excel já arredondou nem aceitar notação científica.
    # BOM, espaço de largura zero, aspas/apóstrofo/="..." do Excel e prefixo NFe não podem derrubar a chave.
    if isinstance(v, str):
        v = re.sub('[﻿​‌‍⁠"\']', '', v).strip()
        v = re.sub(r'^=|^NFe', '', v, flags=re.I).strip()
    if not isinstance(v, str) or not re.fullmatch(r'[0-9./\s-]+', v.strip()):
        raise ErroConfronto('Chave deve ser texto com 44 dígitos; número ou notação científica não são recuperáveis.')
    s = re.sub(r'[^0-9]', '', v)
    if len(s) != 44:
        raise ErroConfronto('Chave inválida: são necessários exatamente 44 dígitos.')
    if s[20:22] != '55':
        raise ErroConfronto('Chave fora do escopo NF-e modelo 55.')
    return s


def data(v):
    if v is None or v == '':
        return ''
    if isinstance(v, (dt.date, dt.datetime)):
        return v.strftime('%Y-%m-%d')
    for fmt in ('%d/%m/%Y', '%Y-%m-%d', '%d%m%Y'):
        try:
            return dt.datetime.strptime(str(v).strip(), fmt).date().isoformat()
        except ValueError:
            pass
    raise ErroConfronto('Data inválida: use DD/MM/AAAA, DDMMAAAA ou AAAA-MM-DD.')


def valor(v, decimal=','):
    if v is None or v == '':
        return None
    s = str(v).strip().replace('R$', '').replace(' ', '')
    if isinstance(v, str):
        padrao = r'(?:[0-9]+|[0-9]{1,3}(?:\.[0-9]{3})+)(?:,[0-9]{1,2})?' if decimal == ',' else r'[0-9]+(?:\.[0-9]{1,2})?'
        if not re.fullmatch(padrao, s):
            raise ErroConfronto('Valor inválido para o separador decimal selecionado.')
        if decimal == ',':
            s = s.replace('.', '').replace(',', '.')
    try:
        d = Decimal(s)
        if not d.is_finite() or d < 0 or d > Decimal('999999999999.99') or d != d.quantize(Decimal('.01')):
            raise InvalidOperation
        return format(d, '.2f')
    except (InvalidOperation, ValueError):
        raise ErroConfronto('Valor monetário inválido.') from None


def operacao(v):
    s = str(v).strip().lower()
    if s in {'0', '0.0', 'entrada', 'entradas'}:
        return 'Entrada'
    if s in {'1', '1.0', 'saida', 'saída', 'saidas', 'saídas'}:
        return 'Saída'
    raise ErroConfronto('Operação inválida: informe Entrada/0 ou Saída/1.')


def situacao(v):
    s = str(v if v is not None else '').strip().lower()
    if s in {'ativa', 'regular'}:
        return '00'
    if s in {'cancelada', 'cancelado'}:
        return '02'
    if re.fullmatch(r'[0-8](?:\.0)?', s):
        s = str(int(float(s))).zfill(2)
    return s if s in ATIVAS | CANCELADAS | {'04', '05'} else 'desconhecida'


def tabela(conteudo, nome, config):
    ext = Path(nome).suffix.lower()
    if len(conteudo) > MAX_ARQUIVO:
        raise ErroConfronto('Limite por arquivo: 10 MB.')
    if ext == '.csv':
        separador = config.get('separador', ';')
        if separador not in (';', ',', '\t'):
            raise ErroConfronto('Separador inválido.')
        linhas = []
        try:
            for r in csv.reader(io.StringIO(texto(conteudo)), delimiter=separador, strict=True):
                linhas.append(r)
                if len(linhas) > MAX_LINHAS + 100:
                    raise ErroConfronto('Limite: 50.000 linhas por arquivo.')
        except (csv.Error, UnicodeError):
            raise ErroConfronto('CSV inválido ou codificação não suportada.') from None
        folhas = []
    elif ext in {'.xls', '.xlsx'}:
        # Limita também a expansão do contêiner antes de chamar o leitor.
        if ext == '.xlsx':
            try:
                with zipfile.ZipFile(io.BytesIO(conteudo)) as z:
                    if sum(i.file_size for i in z.infolist()) > 60 * 1024 * 1024 or len(z.infolist()) > 2000:
                        raise ErroConfronto('Planilha excede o limite de expansão (60 MB).')
            except zipfile.BadZipFile:
                raise ErroConfronto('XLSX inválido.') from None
        try:
            from python_calamine import CalamineWorkbook
            with CalamineWorkbook.from_filelike(io.BytesIO(conteudo)) as wb:
                folhas = wb.sheet_names
                folha = config.get('folha') or folhas[0]
                sheet = wb.get_sheet_by_name(folha)
                if sheet.height > MAX_LINHAS + 100 or sheet.width > 100:
                    raise ErroConfronto('Planilha excede 50.000 linhas ou 100 colunas.')
                linhas = sheet.to_python()
        except ErroConfronto:
            raise
        except Exception:
            raise ErroConfronto('Não foi possível ler a planilha/aba selecionada.') from None
    else:
        raise ErroConfronto('Formato aceito: CSV, XLS, XLSX ou TXT SPED Fiscal.')
    if any(len(r) > 100 or any(len(str(c)) > 2000 for c in r) for r in linhas):
        raise ErroConfronto('Limite: 100 colunas e 2.000 caracteres por célula.')
    try:
        cab = int(config.get('cabecalho', 1)) - 1
    except (ValueError, TypeError):
        raise ErroConfronto('Linha do cabeçalho inválida.') from None
    if not 0 <= cab < min(len(linhas), 100):
        raise ErroConfronto('Selecione a linha de cabeçalho (1 a 100).')
    colunas = [str(v or '').strip() for v in linhas[cab]]
    if not colunas or not any(colunas):
        raise ErroConfronto('Cabeçalho vazio.')
    return colunas, linhas[cab + 1:], folhas, cab + 2


def ler_sped(conteudo, nome, cnpj, cadastro=None, *, identificacoes=None):
    linhas = io.StringIO(texto(conteudo))
    primeira = next(linhas, '')
    if not primeira.startswith('|0000|'):
        raise ErroConfronto('TXT deve ser SPED Fiscal com registro 0000 inicial.')
    h = primeira.strip().split('|')[1:-1]
    if len(h) < 14 or h[6] != cnpj:
        raise ErroConfronto('CNPJ do SPED difere da empresa informada ou leiaute não é EFD ICMS/IPI.')
    inicio, fim = data(h[3]), data(h[4])
    if not inicio or not fim or inicio > fim:
        raise ErroConfronto('Período do SPED inválido.')
    if identificacoes is not None:
        identificacoes['sped'].append((participantes_nfe.nome_limpo(h[5]), inicio, fim))
    registros, erros = [], []
    participantes = defaultdict(set)
    bloco_documentos = encerramento = False
    for n, linha in enumerate(linhas, 2):
        if n > 1000000:
            raise ErroConfronto('Limite: 1.000.000 de linhas no SPED.')
        tipo = linha.split('|', 2)[1] if linha.count('|') >= 2 else ''
        if tipo == 'C001':
            bloco_documentos = True
        if tipo == '9999':
            encerramento = True
        if tipo == '0150':
            p = linha.strip().split('|')[1:-1]
            if len(p) > 5:
                doc_cnpj = participantes_nfe.documento(p[4], 14)
                doc_cpf = participantes_nfe.documento(p[5], 11)
                razao = participantes_nfe.nome_limpo(p[2])
                if p[1].strip():
                    participantes[p[1].strip()].add((doc_cnpj, doc_cpf, razao))
                if cadastro is not None and razao and (doc_cnpj or doc_cpf):
                    cadastro[doc_cnpj or doc_cpf].add(razao)
        if tipo != 'C100':
            continue
        p = linha.strip().split('|')[1:-1]
        if len(p) < 9:
            erros.append({'arquivo': nome, 'linha': n, 'motivo': 'C100 incompleto.'})
            if len(registros) + len(erros) > MAX_LINHAS:
                raise ErroConfronto('Limite: 50.000 C100 modelo 55.')
            continue
        if p[4] != '55' and p[8][20:22] != '55':
            continue
        p += [''] * max(0, 12 - len(p))
        try:
            r = dict(chave=chave(p[8]), operacao=operacao(p[1]), situacao=situacao(p[5]),
                     emissao=campo_opcional(data, p[9], ''), movimento=campo_opcional(data, p[10], ''),
                     valor=campo_opcional(valor, p[11]), cod_part=p[3].strip(), emitente=p[2].strip(),
                     base='escrita', status='', arquivo=nome, linha=n)
            registros.append(r)
        except ErroConfronto as exc:
            erros.append({'arquivo': nome, 'linha': n, 'motivo': str(exc)})
        if len(registros) + len(erros) > MAX_LINHAS:
            raise ErroConfronto('Limite: 50.000 C100 modelo 55.')
    if not registros and not erros and not (bloco_documentos and encerramento):
        raise ErroConfronto('SPED sem C100 modelo 55; não comprova uma base vazia completa.')
    for r in registros:
        r['participantes'] = sorted(participantes.get(r['cod_part'], ()))
    return registros, erros, []


def ler(conteudo, nome, config, cnpj, cadastro=None, *, identificacoes=None):
    if config.get('base') not in {'busca', 'escrita'}:
        raise ErroConfronto('Selecione a origem do arquivo.')
    if Path(nome).suffix.lower() == '.txt':
        if config['base'] != 'escrita':
            raise ErroConfronto('TXT é exclusivo da base SPED Fiscal.')
        return ler_sped(conteudo, nome, cnpj, cadastro, identificacoes=identificacoes)
    if config['base'] == 'busca' and Path(nome).suffix.lower() != '.csv':
        raise ErroConfronto('Busca NF-e aceita os CSVs exportados.')
    cols, linhas, _, primeira = tabela(conteudo, nome, config)
    identificacao_busca = None
    if identificacoes is not None and config['base'] == 'busca' and primeira > 2:
        leitor = csv.reader(io.StringIO(texto(conteudo)), delimiter=config.get('separador', ';'))
        metadados = {normalizar_cabecalho(celulas[0]): ' '.join(celulas[1:]).strip()
                     for celulas in islice(leitor, primeira - 2) if len(celulas) >= 2}
        identificacao_busca = identificar_busca(metadados, cnpj)
        if identificacao_busca is not None:
            identificacoes['busca'].append(identificacao_busca)
    mapa = config.get('mapa', {})
    if not isinstance(mapa, dict) or any(k not in CAMPOS or type(v) is not int or not 0 <= v < len(cols) for k, v in mapa.items()):
        raise ErroConfronto('Mapeamento de colunas inválido.')
    if 'chave' not in mapa or (not config.get('operacao') and 'operacao' not in mapa):
        raise ErroConfronto('Mapeie a chave e informe a operação do arquivo ou sua coluna.')
    if config['base'] == 'busca' and config.get('status') not in STATUS_BUSCA:
        raise ErroConfronto('Informe a categoria do Busca NF-e.')
    if config.get('decimal', ',') not in {',', '.'}:
        raise ErroConfronto('Separador decimal inválido.')
    registros, erros = [], []
    for n, linha in enumerate(linhas, primeira):
        if not any(v is not None and v != '' for v in linha):
            continue
        def campo(k):
            i = mapa.get(k)
            return linha[i] if i is not None and i < len(linha) else ''
        try:
            if 'cnpj' in mapa and re.sub(r'[^0-9]', '', str(campo('cnpj'))) != cnpj:
                raise ErroConfronto('CNPJ da empresa nesta linha difere da empresa informada.')
            r = dict(chave=chave(campo('chave')), operacao=operacao(campo('operacao') if 'operacao' in mapa else config.get('operacao')),
                     situacao=situacao(campo('situacao') if 'situacao' in mapa else config.get('situacao')),
                     valor=campo_opcional(lambda v: valor(v, config.get('decimal', ',')), campo('valor')),
                     emissao=campo_opcional(data, campo('emissao'), ''),
                     movimento=campo_opcional(data, campo('movimento'), ''),
                     base=config['base'], status=config.get('status', ''), arquivo=nome, linha=n)
            registros.append(r)
        except ErroConfronto as exc:
            erros.append({'arquivo': nome, 'linha': n, 'motivo': str(exc)})
    avisos = [] if 'cnpj' in mapa or identificacao_busca is not None else [
        f'{nome}: CNPJ da empresa não verificado no conteúdo; confirme a origem do relatório.']
    return registros, erros, avisos


def ler_xml(conteudo):
    # O XML fiscal tem estrutura pequena e não precisa de DTD nem entidades.
    xml = conteudo.decode('utf-8-sig')
    if '\x00' in xml or re.search(r'<!\s*(?:DOCTYPE|ENTITY)\b', xml, re.I):
        raise ErroConfronto('XML com DTD ou declaração de entidade.')
    try:
        raiz = ET.fromstring(xml)
    except ET.ParseError:
        raise ErroConfronto('XML de NF-e inválido.') from None
    ns = '{http://www.portalfiscal.inf.br/nfe}'
    nfe = raiz if raiz.tag == ns + 'NFe' else raiz.find(ns + 'NFe')
    info = nfe.find(ns + 'infNFe') if nfe is not None else None
    if info is None or not info.get('Id', '').startswith('NFe'):
        raise ErroConfronto('Selecione o XML da NF-e, com a chave no campo infNFe.')
    total = valor(info.findtext(ns + 'total/' + ns + 'ICMSTot/' + ns + 'vNF'), '.')
    if total is None:
        raise ErroConfronto('XML sem valor total da NF-e (vNF).')
    return chave(info.get('Id')[3:]), total


def parear(registros):
    por_chave = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for r in registros:
        por_chave[r['chave']][r['base']][r['operacao']].append(r)
    for k, fontes in sorted(por_chave.items()):
        busca, escrita = fontes['busca'], fontes['escrita']
        for op in sorted(busca.keys() & escrita.keys()):
            yield k, op, busca.pop(op), escrita.pop(op)
        # Depois das correspondências na mesma direção, sobra no máximo
        # uma operação em cada lado para uma chave presente nas duas bases.
        if busca and escrita:
            op, linhas = busca.popitem()
            yield k, op, linhas, escrita.popitem()[1]
        for op in sorted(busca.keys() | escrita.keys()):
            yield k, op, busca.get(op, []), escrita.get(op, [])


def identificar_participante(escrita, chave_nfe, operacao_origem):
    participantes = {(cnpj or cpf, nome) for r in escrita for cnpj, cpf, nome in r.get('participantes', ())}
    documentos = {doc for doc, _ in participantes if doc}
    if len(documentos) > 1:
        return '', '', 'Participantes diferentes no SPED'
    if participantes:
        doc = next(iter(documentos), '')
        nomes = {nome for doc_cadastro, nome in participantes if doc_cadastro == doc and nome}
        if doc or len(nomes) == 1:
            return (next(iter(nomes)) if len(nomes) == 1 else ''), doc, 'Participante do SPED'
    # Nas saídas, a chave identifica o emitente e não contém o documento do cliente.
    referencia = ('Emitente da chave · destinatário não informado'
                  if operacao_origem == 'Saída' else 'Emitente da chave · sem vínculo com o 0150')
    return '', chave_nfe[6:20], referencia


def confrontar(registros, erros, avisos, competencia, cnpj, xmls=None, complementares=None, listagem=''):
    if not re.fullmatch(r'[0-9]{4}-(?:0[1-9]|1[0-2])', competencia or ''):
        raise ErroConfronto('Informe a competência AAAA-MM.')
    resultados = []
    pares = {}
    xmls = xmls or {}
    por_operacao = {op: dict.fromkeys(GRUPOS, 0) for op in ('Entrada', 'Saída')}
    for k, op, busca, escrita in parear(registros):
        if busca and escrita:
            grupo = 'bateu'
        elif busca:
            grupo = 'busca'
        else:
            grupo = 'sped'
        por_operacao[op][grupo] += 1
        xml = xmls.get(k, []) if busca else []
        valores_busca = {r['valor'] for r in busca if r['valor'] is not None} | {total for _, total in xml}
        valores_sped = {r['valor'] for r in escrita if r['valor'] is not None}
        nome, doc, referencia = identificar_participante(escrita, k, op)
        resultados.append(dict(
            operacao=op, chave=k, numero=k[25:34].lstrip('0') or '0', grupo=grupo,
            participante=nome, documento_participante=doc, referencia_participante=referencia,
            status=GRUPOS[grupo], categorias=sorted({r['status'] for r in busca}),
            situacao_sped=', '.join(sorted({r['situacao'] for r in escrita})),
            operacao_sped=', '.join(sorted({r['operacao'] for r in escrita})),
            valor_busca=' / '.join(sorted(valores_busca)), valor_escrita=' / '.join(sorted(valores_sped)),
            emissao=' / '.join(sorted({r['emissao'] for r in busca if r['emissao']})),
            emissao_sped=' / '.join(sorted({r['emissao'] for r in escrita if r['emissao']})),
            movimento=' / '.join(sorted({r['movimento'] for r in escrita if r['movimento']})),
            competencia=competencia,
            fontes=[f"{r['arquivo']}:{r['linha']}" for r in busca + escrita] + [nome for nome, _ in xml],
            emitente_sped=', '.join(sorted({r.get('emitente', '') for r in escrita if r.get('emitente')})),
        ))
        pares[id(resultados[-1])] = (busca, escrita)
    ctx = diagnostico_nfe.Contexto(cnpj, competencia, resultados, complementares, listagem)
    diagnostico_nfe.diagnosticar(resultados, pares, ctx)

    resumo = dict(total=len(resultados), invalidas=len(erros), por_operacao=por_operacao,
                  quadro=diagnostico_nfe.quadro(resultados))
    return dict(cnpj=cnpj, competencia=competencia, resultados=resultados, erros=erros,
                avisos=sorted(set(avisos)), resumo=resumo)


def executar(arquivos, configs, competencia, cnpj, *, operacao_busca=None, anexos=(),
             buscar_local=None, buscar_publico=None, complementares=None, listagem=''):
    cnpj = re.sub(r'[^0-9]', '', cnpj or '')
    if len(cnpj) != 14:
        raise ErroConfronto('Informe o CNPJ da empresa (14 dígitos).')
    if not isinstance(configs, list) or not 2 <= len(configs) <= MAX_ARQUIVOS or len(configs) != len(arquivos):
        raise ErroConfronto('Envie de 2 a 16 arquivos com os respectivos mapeamentos.')
    if any(not isinstance(c, dict) for c in configs):
        raise ErroConfronto('Configurações inválidas.')
    if {c.get('base') for c in configs} != {'busca', 'escrita'}:
        raise ErroConfronto('Envie ao menos uma base Busca NF-e e uma base Escrita/SPED.')
    if len(arquivos) + len(anexos) > MAX_ARQUIVOS:
        raise ErroConfronto('Limite de 16 arquivos, incluindo os XMLs.')
    registros, erros, avisos, total = [], [], [], 0
    cadastro = defaultdict(set)
    identificacoes = {'sped': [], 'busca': []}
    for (nome, conteudo), config in zip(arquivos, configs):
        total += len(conteudo)
        if len(conteudo) > MAX_ARQUIVO or total > MAX_TOTAL:
            raise ErroConfronto('Limite: 10 MB por arquivo e 30 MB por confronto.')
        r, e, a = ler(conteudo, nome, config, cnpj, cadastro, identificacoes=identificacoes)
        registros.extend(r)
        erros.extend(e)
        avisos.extend(a)
        if not r:
            avisos.append(f'{nome}: nenhum registro válido; esta base não comprova cobertura completa.')
        if len(registros) + len(erros) > MAX_LINHAS:
            raise ErroConfronto('Limite por confronto: 50.000 registros.')
    if operacao_busca:
        chaves_b = {r['chave'] for r in registros if r['base'] == 'busca'}
        chaves_e = {r['chave'] for r in registros if r['base'] == 'escrita' and r['operacao'] == operacao_busca}
        registros = [r for r in registros if r['operacao'] == operacao_busca
                     or (r['chave'] in chaves_b and r['chave'] not in chaves_e)]
    xmls = defaultdict(list)
    chaves_b = {r['chave'] for r in registros if r['base'] == 'busca'}
    for nome, conteudo in anexos:
        total += len(conteudo)
        if len(conteudo) > MAX_ARQUIVO or total > MAX_TOTAL:
            raise ErroConfronto('Limite: 10 MB por arquivo e 30 MB por confronto.')
        try:
            if Path(nome).suffix.lower() != '.xml':
                raise ErroConfronto('Anexo deve ser um XML de NF-e.')
            k, total_nfe = ler_xml(conteudo)
            if k not in chaves_b:
                avisos.append(f'{nome}: chave fora do Busca NF-e enviado.')
            else:
                xmls[k].append((nome, total_nfe))
        except (ErroConfronto, UnicodeError) as exc:
            erros.append({'arquivo': nome, 'linha': '—', 'motivo': str(exc)})
    if erros:
        avisos.append('Há linhas inválidas excluídas do cruzamento. Os totais são provisórios; corrija e reenvie.')
    for op in sorted({operacao_busca} if operacao_busca else {r['operacao'] for r in registros}):
        cats = {r['status'] for r in registros if r['operacao'] == op and r['base'] == 'busca'}
        if 'baixadas' not in cats:
            avisos.append(f'{op}: sem registros de Baixadas; confira se a categoria foi enviada e cobre o período.')
        if not any(r['base'] == 'escrita' and r['operacao'] == op for r in registros):
            avisos.append(f'{op}: escrita sem registros válidos; confirme a cobertura antes de concluir omissão.')
    resultado = confrontar(registros, erros, avisos, competencia, cnpj, xmls, complementares, listagem)
    fontes = identificacoes['sped'] + identificacoes['busca']
    resultado['empresa'] = next((nome for nome, _, _ in fontes if nome), '')
    resultado['periodos'] = sorted({(inicio, fim) for _, inicio, fim in
                                    (identificacoes['sped'] or identificacoes['busca']) if inicio and fim})
    participantes_nfe.completar(resultado['resultados'], cadastro, cnpj, buscar_local, buscar_publico)
    # Sugestão de abordagem ao cliente: só para a tela (o Word vai ao cliente e não a inclui).
    resultado['abordagem'] = abordagem_nfe.gerar(resultado)
    return resultado


ALIASES = {
    'chave': {'chave da nf e', 'chave nf e', 'chave de acesso'},
    'emissao': {'data de emissao', 'data emissao', 'emissao'},
    'valor': {'valor total', 'valor total da nf e'},
    'numero': {'numero da nota', 'numero da nf e'},
}
# Última parte da "Listagem" do CSV original -> categoria do Busca NF-e.
CATEGORIAS_LISTAGEM = (('nao enviad', 'boxe'), ('nao serao', 'nao_baixadas'), ('aguardando', 'aguardando'),
                       ('cancel', 'canceladas'), ('deneg', 'denegadas'), ('inutiliz', 'inutilizadas'),
                       ('enviad', 'enviadas'), ('baixad', 'baixadas'))


def csv_original(conteudo):
    """Lê os metadados e o mapa de colunas de uma exportação original do Histórico do Busca NF-e."""
    relatorio = texto(conteudo)
    for separador in (';', '\t', ','):
        metadados = {}
        mapa = {}
        try:
            for linha, celulas in enumerate(csv.reader(io.StringIO(relatorio), delimiter=separador, strict=True), 1):
                if linha > 100:
                    break
                campos = [normalizar_cabecalho(c) for c in celulas]
                if not campos:
                    continue
                mapa = {nome: campos.index(coluna) for nome, opcoes in ALIASES.items()
                        if (coluna := next((c for c in campos if c in opcoes), None)) is not None}
                if 'chave' in mapa:
                    break
                if len(celulas) >= 2:
                    metadados[campos[0]] = ' '.join(celulas[1:]).strip()
            else:
                mapa = {}
        except csv.Error:
            continue
        if 'chave' in mapa and linha <= 100 and 'listagem' in metadados:
            break
    else:
        raise ErroConfronto('Não encontrei a chave e a listagem no CSV. Use o arquivo original do Busca NF-e.')
    partes = [normalizar_cabecalho(parte) for parte in metadados['listagem'].split('>')]
    if len({'entradas', 'saidas'} & set(partes)) != 1:
        raise ErroConfronto('Selecione uma exportação de Entradas ou de Saídas do Busca NF-e.')
    categoria = next((c for termo, c in CATEGORIAS_LISTAGEM if termo in partes[-1]), '')
    if not categoria:
        raise ErroConfronto('Listagem do Busca NF-e não reconhecida: ' + metadados['listagem'])
    cnpj = re.sub(r'[^0-9]', '', metadados.get('cnpj', ''))
    if len(cnpj) != 14:
        raise ErroConfronto('O CSV não informa o CNPJ da empresa. Exporte novamente pelo Busca NF-e.')
    periodo = re.findall(r'\d{2}/\d{2}/\d{4}', metadados.get('periodo de emissao', ''))
    if len(periodo) != 2:
        raise ErroConfronto('O CSV não informa o período. Exporte novamente pelo Busca NF-e.')
    return dict(op='Entrada' if 'entradas' in partes else 'Saída', categoria=categoria, cnpj=cnpj,
                periodo=[data(d) for d in periodo], mapa=mapa, cabecalho=linha, separador=separador,
                listagem=' > '.join(p.strip() for p in metadados['listagem'].split('>')[1:]))


def executar_automatico(arquivos, *, anexos=(), buscar_local=None, buscar_publico=None):
    """Reconhece a exportação original de Baixadas do Histórico do Busca NF-e.

    Ordem: CSV de NF-es Baixadas (define a operação), TXT do SPED e, opcionalmente, outros CSVs originais do
    Busca NF-e do mesmo CNPJ e período. Os da mesma operação entram no cruzamento com a sua categoria; os da
    outra operação (ex.: Saídas, onde ficam as entradas de emissão própria) servem só para explicar o motivo.
    """
    extensoes = [Path(nome).suffix.lower() for nome, _ in arquivos]
    if len(arquivos) < 2 or extensoes[:2] != ['.csv', '.txt'] or any(e != '.csv' for e in extensoes[2:]):
        raise ErroConfronto('Selecione o CSV original das NF-es Baixadas e o TXT do SPED Fiscal.')
    if len(arquivos) > 6:
        raise ErroConfronto('Envie no máximo 4 CSVs complementares do Busca NF-e.')
    if any(len(conteudo) > MAX_ARQUIVO for _, conteudo in arquivos):
        raise ErroConfronto('Cada arquivo pode ter até 10 MB.')

    principal = csv_original(arquivos[0][1])
    if principal['categoria'] != 'baixadas':
        raise ErroConfronto('Selecione a exportação de NF-es Baixadas de Entradas ou Saídas.')
    op, cnpj = principal['op'], principal['cnpj']

    txt = texto(arquivos[1][1]).strip()
    primeiro = txt.partition('\n')[0].strip().split('|')
    if len(primeiro) < 16 or primeiro[1] != '0000':
        raise ErroConfronto('O TXT selecionado deve ser o arquivo do SPED Fiscal.')
    if not re.fullmatch(r'\|9999\|[0-9]+\|', txt.rsplit('\n', 1)[-1].strip()):
        raise ErroConfronto('O TXT do SPED está incompleto. Aguarde o ERP terminar de gerar o arquivo.')
    if primeiro[7] != cnpj:
        raise ErroConfronto('O CSV e o TXT são de empresas diferentes.')
    inicio, fim = data(primeiro[4]), data(primeiro[5])
    if principal['periodo'] != [inicio, fim] or inicio[:7] != fim[:7]:
        raise ErroConfronto('Selecione o CSV e o TXT do mesmo intervalo dentro de um único mês.')

    entram = [arquivos[0], arquivos[1]]
    configs = [dict(base='busca', status='baixadas', operacao=op, mapa=principal['mapa'],
                    cabecalho=principal['cabecalho'], separador=principal['separador']), {'base': 'escrita'}]
    complementares = defaultdict(list)
    for nome, conteudo in arquivos[2:]:
        extra = csv_original(conteudo)
        if extra['cnpj'] != cnpj:
            raise ErroConfronto(f'{nome}: CSV de outra empresa.')
        if extra['periodo'] != [inicio, fim]:
            raise ErroConfronto(f'{nome}: período diferente do SPED.')
        config = dict(base='busca', status=extra['categoria'], operacao=extra['op'], mapa=extra['mapa'],
                      cabecalho=extra['cabecalho'], separador=extra['separador'])
        if extra['op'] == op:
            if extra['categoria'] == 'baixadas':
                raise ErroConfronto(f'{nome}: repete as NF-es Baixadas de {op.lower()}s.')
            entram.append((nome, conteudo))
            configs.append(config)
            continue
        # Outra operação: não entra na contagem, só explica (ex.: entrada própria listada em Saídas).
        _, linhas, _, _ = tabela(conteudo, nome, config)
        for linha in linhas:
            try:
                complementares[chave(linha[extra['mapa']['chave']])].append(extra['listagem'])
            except (ErroConfronto, IndexError):
                pass

    resultado = executar(entram, configs, inicio[:7], cnpj, operacao_busca=op, anexos=anexos,
                         buscar_local=buscar_local, buscar_publico=buscar_publico,
                         complementares=dict(complementares), listagem=principal['listagem'])
    resultado['operacao'] = op
    resultado['complementares'] = [nome for nome, _ in arquivos[2:]]
    return resultado


def excel(resultado):
    wb = Workbook()
    ws = wb.active
    ws.title = 'Resumo'
    resumo = resultado['resumo']
    for linha in [('Confronto NF-e', resultado['cnpj']), ('Competência', resultado['competencia']),
                  ('Total analisado', resumo['total']), ('Linhas inválidas', resumo['invalidas']),
                  ('Grupo', 'Entradas', 'Saídas'),
                  ('Todas', sum(resumo['por_operacao']['Entrada'].values()), sum(resumo['por_operacao']['Saída'].values())),
                  *[(GRUPOS[grupo], resumo['por_operacao']['Entrada'][grupo], resumo['por_operacao']['Saída'][grupo])
                    for grupo in ('busca', 'sped')],
                  ('Escopo', 'Bases enviadas; ausências exigem revisão; não altera o ERP.'),
                  *[('Aviso', a) for a in resultado['avisos']]]:
        n = ws.max_row + 1 if ws.cell(1, 1).value is not None else 1
        for i, v in enumerate(linha, 1):
            _celula(ws, n, i, v)
    if resumo.get('quadro'):
        ws.append([])
        ws.append(['Quadro diagnóstico por causa', 'Operação', 'Resultado', 'Natureza', 'Motivo', 'Notas'])
        for q in resumo['quadro']:
            n = ws.max_row + 1
            for i, v in enumerate(('', q['operacao'], GRUPOS[q['grupo']], q['natureza_rotulo'],
                                   q['motivo_rotulo'] + ' — ' + q['motivo'], q['quantidade']), 1):
                _celula(ws, n, i, v)
    colunas = {'operacao': 'Operação Busca / referência', 'chave': 'Chave NF-e', 'numero': 'Número',
               'status': 'Resultado', 'motivo_rotulo': 'Motivo identificado', 'natureza_rotulo': 'Natureza',
               'motivo': 'Motivo', 'explicacao': 'Explicação', 'categorias': 'Categoria Busca',
               'situacao_sped': 'COD_SIT', 'operacao_sped': 'Operação SPED', 'valor_busca': 'Valor CSV/XML',
               'valor_escrita': 'VL_DOC', 'emissao': 'Emissão Busca', 'emissao_sped': 'DT_DOC',
               'movimento': 'DT_E_S', 'competencia': 'Competência', 'fontes': 'Origem',
               'documento_formatado': 'CNPJ', 'participante': 'Fornecedor / Participante',
               'referencia_participante': 'Referência do participante'}
    for grupo, nome in ((None, 'Todas'), ('busca', 'Só no Busca NF-e'), ('sped', 'Só no SPED')):
        folha = wb.create_sheet(nome)
        folha.append(list(colunas.values()))
        for r in resultado['resultados']:
            if grupo is None or r['grupo'] == grupo:
                n = folha.max_row + 1
                for i, campo in enumerate(colunas, 1):
                    v = r.get(campo, '')
                    s = ' | '.join(v) if isinstance(v, list) else str(v)
                    # Preserve chaves completas e rastreabilidade sem truncar a 200 caracteres.
                    s = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', s)[:32767]
                    if campo == 'documento_formatado' and len(r['documento_participante']) == 11:
                        s = 'CPF ' + s
                    _celula(folha, n, i, s)
        folha.freeze_panes = 'A2'
        folha.auto_filter.ref = folha.dimensions
    if resultado['erros']:
        ws.append(['Arquivo com linha inválida', 'Linha', 'Motivo'])
        for erro in resultado['erros']:
            n = ws.max_row + 1
            for i, campo in enumerate(('arquivo', 'linha', 'motivo'), 1):
                _celula(ws, n, i, _texto(erro[campo]))
    for folha in wb:
        for cell in folha[1]:
            cell.font = Font(bold=True, color='FFFFFF')
            cell.fill = PatternFill('solid', fgColor='183257')
        for col in folha.columns:
            largo = col[0].value in {'Chave NF-e', 'Fornecedor / Participante', 'Referência do participante',
                                     'Motivo'}
            larguras = {'Explicação': 90}
            folha.column_dimensions[col[0].column_letter].width = larguras.get(col[0].value, 48 if largo else 26)
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()
