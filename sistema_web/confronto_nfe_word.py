"""Relatório de pendências do confronto, gerado para um único download."""
import datetime as dt
import io
import re
from collections import defaultdict
from decimal import Decimal

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from werkzeug.utils import secure_filename

from .participantes_nfe import formata_documento

MIMETYPE = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
CONTROLES_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]')


def data_br(datas):
    return re.sub(r'\b(\d{4})-(\d{2})-(\d{2})\b', r'\3/\2/\1', datas) or '—'


def valor_br(valores):
    if not valores:
        return '—'
    return ' / '.join(f'R$ {Decimal(v):,.2f}'.translate(str.maketrans(',.', '.,'))
                      for v in valores.split(' / '))


def tabela(doc, colunas, larguras, linhas, *, chave=False, numeros=()):
    table = doc.add_table(rows=1, cols=len(colunas))
    table.style = 'Table Grid'
    table.autofit = False
    for coluna, cm in zip(table.columns, larguras):
        coluna.width = Cm(cm)

    def preencher(linha, textos, cabecalho=False):
        props = linha._tr.get_or_add_trPr()
        props.append(OxmlElement('w:cantSplit'))
        if cabecalho:
            props.append(OxmlElement('w:tblHeader'))
        for i, (celula, texto) in enumerate(zip(linha.cells, textos)):
            celula.width = Cm(larguras[i])
            p = celula.paragraphs[0]
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.keep_with_next = cabecalho
            if i in numeros:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            run = p.add_run(CONTROLES_XML.sub('', str(texto)))
            run.font.size = Pt(10)
            if cabecalho:
                fundo = OxmlElement('w:shd')
                fundo.set(qn('w:fill'), '183257')
                celula._tc.get_or_add_tcPr().append(fundo)
                run.bold = True
                run.font.color.rgb = RGBColor.from_string('FFFFFF')
            elif chave and i == len(colunas) - 1:
                run.font.name = 'Consolas'
                run.font.size = Pt(9)
                celula._tc.get_or_add_tcPr().append(OxmlElement('w:noWrap'))

    preencher(table.rows[0], colunas, cabecalho=True)
    for valores in linhas:
        preencher(table.add_row(), valores)


def dados_nota(nota):
    documento = nota['documento_formatado']
    if len(nota['documento_participante']) == 11:
        documento = 'CPF ' + documento
    participante = nota['participante']
    if nota['referencia_participante'].startswith('Emitente da chave · destinatário não informado'):
        participante += '\nEmitente da chave. Destinatário não informado.'
    return participante, documento, f"{nota['numero']} / {nota['chave'][22:25]}"


def ordenar(notas):
    ordem = {'acao': 0, 'conferir': 1, 'esperado': 2}
    return sorted(notas, key=lambda n: (ordem.get(n.get('natureza'), 3), n.get('motivo_rotulo', ''), n['chave']))


def resumo(doc, resultado):
    doc.add_heading('Resumo do batimento', level=1)
    linhas = []
    operacoes = resultado['resumo']['por_operacao']
    for op, rotulo in (('Entrada', 'Entradas'), ('Saída', 'Saídas')):
        if resultado.get('operacao') and op != resultado['operacao']:
            linhas.append((rotulo + ' (fora do escopo)', '—', '—', '—', '—'))
            continue
        grupos = operacoes[op]
        linhas.append((rotulo, sum(grupos.values()), grupos['bateu'], grupos['busca'], grupos['sped']))
    tabela(doc, ('Operação', 'Notas analisadas', 'Bateram', 'Só no Busca NF-e\nFaltando no SPED',
                 'Só no SPED\nFaltando no Busca NF-e'), (5.3, 4.3, 3.1, 7.3, 7.3), linhas,
           numeros=(1, 2, 3, 4))


def quadro_diagnostico(doc, resultado):
    quadro = resultado['resumo'].get('quadro') or []
    if not quadro:
        return
    doc.add_heading('Quadro diagnóstico por causa', level=1)
    p = doc.add_paragraph('Motivo provável de cada divergência, identificado pela chave de 44 dígitos, pelo C100 '
                          '(IND_EMIT, COD_SIT, DT_DOC, DT_E_S) e pelas listagens do Busca NF-e. É um indício para '
                          'orientar a conferência; a decisão continua com quem confere.')
    p.paragraph_format.keep_with_next = True
    rotulos = {'busca': 'Só no Busca NF-e', 'sped': 'Só no SPED', 'bateu': 'Bateu (com ressalva)'}
    tabela(doc, ('Operação / resultado', 'Natureza', 'Motivo identificado', 'O que fazer', 'Notas'),
           (4.4, 3.2, 9.3, 8.0, 2.4),
           ((f"{q['operacao']}\n{rotulos[q['grupo']]}", q['natureza_rotulo'], q['motivo'], q['orientacao'],
             q['quantidade']) for q in quadro), numeros=(4,))


def correcoes(doc, pendencias):
    for numero, op in enumerate(('Entrada', 'Saída'), 1):
        faltando = pendencias.get((op, 'busca'), ())
        so_sped = pendencias.get((op, 'sped'), ())
        if not faltando and not so_sped:
            continue
        doc.add_heading(f'Seção {numero} — Correções de {op}s', level=1)
        if faltando:
            doc.add_heading('Notas faltando no SPED (Só no Busca NF-e)', level=2)
            p = doc.add_paragraph(
                'Ordenadas pela natureza do motivo: primeiro as que exigem ação. Se couber, baixe o XML pelo '
                'Busca NF-e ou BOX-e e importe na Escrita Fiscal do ERP.')
            p.paragraph_format.keep_with_next = True
            tabela(doc, ('Fornecedor / Participante', 'CNPJ / CPF', 'Nº NF / Série', 'Data de emissão',
                         'Motivo identificado', 'Chave de acesso (44 dígitos)'), (5.0, 3.5, 2.6, 2.4, 4.8, 9.0),
                   ((*dados_nota(n), data_br(n['emissao']), n.get('motivo', ''), n['chave'])
                    for n in ordenar(faltando)), chave=True)
        if so_sped:
            doc.add_heading('Notas constantes apenas no SPED (Só no SPED)', level=2)
            p = doc.add_paragraph(
                'Ordenadas pela natureza do motivo: primeiro as que exigem ação. Localize o lançamento na '
                'Escrita Fiscal pela chave antes de decidir pela correção.')
            p.paragraph_format.keep_with_next = True
            tabela(doc, ('Fornecedor / Participante', 'CNPJ / CPF', 'Nº NF / Série', 'DT_DOC / DT_E_S',
                         'Valor (VL_DOC)', 'Motivo identificado', 'Chave de acesso (44 dígitos)'),
                   (4.0, 3.2, 2.4, 2.3, 2.6, 3.8, 9.0),
                   ((*dados_nota(n), f"{data_br(n['emissao_sped'])}\n{data_br(n['movimento'])}",
                     valor_br(n['valor_escrita']), n.get('motivo', ''), n['chave']) for n in ordenar(so_sped)),
                   chave=True, numeros=(4,))


def gerar(resultado):
    doc = Document()
    titulo = 'Relatório de Correção — Confronto de NF-e'
    doc.core_properties.title = titulo
    doc.core_properties.author = 'Sistema de Gestão Contábil e Fiscal'
    doc.styles['Normal'].font.name = 'Calibri'
    doc.styles['Normal'].font.size = Pt(11)
    doc.styles['Normal'].paragraph_format.space_after = Pt(5)
    for nome in ('Title', 'Heading 1', 'Heading 2'):
        estilo = doc.styles[nome]
        estilo.font.color.rgb = RGBColor.from_string('183257')
        estilo.paragraph_format.space_before = Pt(9)
        estilo.paragraph_format.space_after = Pt(5)

    papel = doc.sections[0]
    papel.orientation = WD_ORIENT.LANDSCAPE
    papel.page_width, papel.page_height = Cm(29.7), Cm(21)
    papel.left_margin = papel.right_margin = Cm(1.2)
    papel.top_margin = papel.bottom_margin = Cm(1.4)

    doc.add_heading(titulo, level=0)
    competencia = resultado['competencia']
    ano, mes = competencia.split('-')
    empresa = CONTROLES_XML.sub('', resultado['empresa'])
    doc.add_paragraph(f"Empresa  {empresa or 'Razão social não informada nos arquivos'}"
                      f"\nCNPJ  {formata_documento(resultado['cnpj'])}"
                      f"\nCompetência  {mes}/{ano}")
    if resultado['periodos']:
        periodos = ', '.join(f'{data_br(i)} a {data_br(f)}' for i, f in resultado['periodos'])
        doc.add_paragraph(f'Período nos arquivos  {periodos}')
    emissao = dt.datetime.now().astimezone()
    doc.add_paragraph(f'Emitido em {emissao:%d/%m/%Y às %H:%M:%S} (UTC{emissao:%z})')
    resumo(doc, resultado)

    pendencias = defaultdict(list)
    for nota in resultado['resultados']:
        if nota['grupo'] in ('busca', 'sped'):
            pendencias[nota['operacao'], nota['grupo']].append(nota)
    if not pendencias:
        if resultado['resumo']['invalidas']:
            doc.add_paragraph('Nenhuma pendência foi identificada entre as linhas válidas. '
                              'Revise as linhas inválidas antes de concluir a conferência.')
        elif not resultado['resumo']['total']:
            doc.add_paragraph('Nenhuma nota foi analisada. Confirme se os arquivos cobrem o período informado.')
        else:
            doc.add_paragraph('O confronto dos arquivos enviados fechou sem pendências de presença no período.')
    quadro_diagnostico(doc, resultado)
    if resultado['avisos']:
        doc.add_heading('Cobertura dos arquivos', level=2)
        for aviso in resultado['avisos']:
            doc.add_paragraph(CONTROLES_XML.sub('', aviso), style='List Bullet')
    correcoes(doc, pendencias)

    base = re.sub(r'_+', '_', secure_filename(empresa))[:100].rstrip('._-') or resultado['cnpj']
    saida = io.BytesIO()
    doc.save(saida)
    saida.seek(0)
    return saida, f'Correcao_NFe_{base}_{competencia}.docx'
