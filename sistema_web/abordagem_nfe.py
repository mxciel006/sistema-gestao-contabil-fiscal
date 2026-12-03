"""Sugestão de abordagem ao cliente após o Confronto de NF-e (só na tela; nunca vai para o Word).

Entra na mensagem apenas o que depende de retorno ou documento do cliente, em linguagem de empresário (sem
C100, IND_EMIT, COD_SIT). Fica de fora tudo o que é "Não é erro" e os ajustes internos da escrituração
(chave digitada errada, duplicidade, nota só no SPED), que a própria equipe corrige.
Texto montado por modelo fixo, sem serviço externo.
"""
from __future__ import annotations

from collections import Counter, defaultdict

# Motivo (diagnostico_nfe) -> assunto da mensagem. Só itens de natureza "acao"/"conferir" que pedem o cliente.
ASSUNTOS = {
    'omissao': 'sem_xml',
    'xml_pendente': 'sem_xml',
    'avulsa': 'sem_xml',  # do lado do Busca NF-e: NFA-e emitida contra a empresa e ainda não lançada
    'fim_do_mes': 'fim_do_mes',
    'cancelada_ativa': 'cancelada',
    'operacao_trocada': 'outras',
    'valor_divergente': 'outras',
}
SEM_NOME = {'Nome não localizado', 'Participante não identificado'}
ORDEM = ('sem_xml', 'fim_do_mes', 'cancelada', 'outras')
MAX_FORNECEDORES = 5
MAX_NOTAS = 4


def _fornecedor(r):
    nome = (r.get('participante') or '').strip()
    doc = r.get('documento_formatado') or ''
    if nome and nome not in SEM_NOME:
        return nome
    return f'CNPJ {doc}' if doc and doc != 'Documento não informado' else 'Fornecedor não identificado'


def _data_curta(iso):
    return f'{iso[8:10]}/{iso[5:7]}' if len(iso or '') >= 10 else ''


def _qtd(n, singular, plural):
    return f'{n} {singular if n == 1 else plural}'


def _resumo_fornecedores(notas):
    """'FORNECEDOR A (NF 1, 2), FORNECEDOR B (NF 3)' com no máximo 5 fornecedores e 4 notas cada."""
    por = defaultdict(list)
    for r in notas:
        por[_fornecedor(r)].append(r['numero'])
    ordem = sorted(por.items(), key=lambda i: (-len(i[1]), i[0]))
    partes = []
    for nome, numeros in ordem[:MAX_FORNECEDORES]:
        lista = ', '.join(numeros[:MAX_NOTAS]) + (f' e mais {len(numeros) - MAX_NOTAS}' if len(numeros) > MAX_NOTAS else '')
        partes.append(f'{nome} (NF {lista})')
    resto = len(ordem) - MAX_FORNECEDORES
    if resto > 0:
        partes.append(_qtd(resto, 'outro fornecedor', 'outros fornecedores'))
    return partes


def _topicos(itens):
    """[(titulo, frase_resumo, [detalhes], pedido)] na ordem dos assuntos."""
    grupos = defaultdict(list)
    for r in itens:
        grupos[ASSUNTOS[r['motivo_codigo']]].append(r)
    topicos = []
    for assunto in ORDEM:
        notas = grupos.get(assunto)
        if not notas:
            continue
        n = len(notas)
        if assunto == 'sem_xml':
            topicos.append((
                'Notas emitidas para a empresa e não lançadas',
                f'{_qtd(n, "nota fiscal foi emitida", "notas fiscais foram emitidas")} para o CNPJ da empresa no mês '
                f'e {"não consta" if n == 1 else "não constam"} nos lançamentos.',
                _resumo_fornecedores(notas),
                'Pode confirmar se essas compras foram recebidas? Se sim, por favor envie os XMLs (ou DANFEs). '
                'Se alguma foi devolvida ou recusada, nos avise para registrarmos.'))
        elif assunto == 'fim_do_mes':
            datas = sorted({_data_curta(r.get('emissao', '').split(' / ')[0]) for r in notas} - {''})
            periodo = f' ({datas[0]} a {datas[-1]})' if len(datas) > 1 else (f' ({datas[0]})' if datas else '')
            topicos.append((
                'Notas emitidas nos últimos dias do mês',
                f'{_qtd(n, "nota foi emitida", "notas foram emitidas")} no fim do mês{periodo}.',
                _resumo_fornecedores(notas),
                'A mercadoria chegou ainda neste mês ou só no mês seguinte? Com essa informação lançamos cada nota '
                'no mês certo.'))
        elif assunto == 'cancelada':
            topicos.append((
                'Notas canceladas na SEFAZ',
                f'{_qtd(n, "nota consta", "notas constam")} como cancelada na SEFAZ, mas aparece como operação '
                'realizada.',
                _resumo_fornecedores(notas),
                'Pode confirmar se a operação foi realmente cancelada ou recusada?'))
        else:
            topicos.append((
                'Outros pontos para confirmar',
                f'{_qtd(n, "nota apresenta", "notas apresentam")} diferença de valor ou de tipo de operação '
                '(compra x venda) entre o documento e o registro.',
                _resumo_fornecedores(notas),
                'Se tiver o documento original dessas notas, por favor nos envie para conferirmos.'))
    return topicos


def gerar(resultado):
    """Devolve dict(acionar, itens, topicos, whatsapp, email_assunto, email_corpo, aviso)."""
    # A NFA-e só pede o cliente quando está no Busca NF-e e não foi lançada; a já lançada é ajuste interno.
    itens = [r for r in resultado['resultados']
             if r.get('motivo_codigo') in ASSUNTOS and r.get('natureza') in ('acao', 'conferir')
             and not (r['motivo_codigo'] == 'avulsa' and r['grupo'] != 'busca')]
    competencia = resultado['competencia']
    mes = f'{competencia[5:7]}/{competencia[:4]}'
    empresa = (resultado.get('empresa') or '').strip() or f'CNPJ {resultado["cnpj"]}'
    if not itens:
        esperados = Counter(r.get('natureza') for r in resultado['resultados'] if r['grupo'] != 'bateu')
        aviso = ('Não há necessidade de acionar o cliente neste fechamento: '
                 + ('o batimento fechou sem diferenças.' if not esperados else
                    'as diferenças encontradas não dependem de retorno do cliente (notas de outro mês, emissão '
                    'própria ou ajustes internos da escrituração).'))
        return dict(acionar=False, itens=0, topicos=[], whatsapp='', email_assunto='', email_corpo='', aviso=aviso)

    topicos = _topicos(itens)
    total = len(itens)

    wa = [f'Olá! Tudo bem? 😊',
          '',
          f'Fizemos a conferência das notas fiscais de *{empresa}* referente a *{mes}* e precisamos da sua ajuda '
          f'com {_qtd(len(topicos), "ponto", "pontos")} ({_qtd(total, "nota", "notas")}):',
          '']
    for i, (titulo, frase, detalhes, pedido) in enumerate(topicos, 1):
        wa.append(f'*{i}. {titulo}*')
        wa.append(frase)
        wa += [f'• {d}' for d in detalhes]
        wa.append(f'👉 {pedido}')
        wa.append('')
    wa += ['📎 O detalhamento completo, nota a nota, está no relatório em anexo.',
           'Assim que puder, nos retorne por aqui. Isso evita divergências com o Fisco. Obrigado!']

    assunto = f'Conferência Fiscal {mes} – Pendências de NF-e | {empresa}'
    em = ['Prezado(a), bom dia.',
          '',
          f'Concluímos a conferência das notas fiscais eletrônicas de {empresa} referente à competência {mes}, '
          'comparando as notas emitidas para a empresa na SEFAZ com os lançamentos fiscais do período.',
          '',
          f'Para concluirmos o fechamento sem divergências com o Fisco, precisamos da sua confirmação em '
          f'{_qtd(len(topicos), "ponto", "pontos")} ({_qtd(total, "nota", "notas")}):',
          '']
    for i, (titulo, frase, detalhes, pedido) in enumerate(topicos, 1):
        em.append(f'{i}. {titulo}')
        em.append(f'   {frase}')
        em += [f'   - {d}' for d in detalhes]
        em.append(f'   {pedido}')
        em.append('')
    em += ['Segue em anexo o relatório com o detalhamento de cada nota (fornecedor, número, data e chave de acesso).',
           '',
           'Pedimos, por gentileza, o retorno com as confirmações e o envio dos XMLs pendentes. Ficamos à '
           'disposição para qualquer dúvida.',
           '',
           'Atenciosamente,']
    return dict(acionar=True, itens=total, topicos=[t[0] for t in topicos], whatsapp='\n'.join(wa),
                email_assunto=assunto, email_corpo='\n'.join(em), aviso='')
