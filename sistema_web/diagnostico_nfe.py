"""Motivo provável de cada divergência do Confronto de NF-e (Busca NF-e × SPED).

Usa só o que está nos arquivos enviados: a chave de 44 dígitos (UF, AAMM, CNPJ do emitente, modelo, série,
número, DV), os campos do C100 (IND_OPER, IND_EMIT, COD_SIT, DT_DOC, DT_E_S, VL_DOC), o 0150 e as categorias
dos CSVs do Busca NF-e. O resultado é um indício para orientar a conferência, nunca uma correção automática.

Natureza do motivo (filtro da tela):
  esperado  -> não é erro (outra competência, emissão própria listada em Saídas);
  conferir  -> depende de confirmação humana (fim do mês, NFA-e avulsa, situação especial);
  acao      -> exige correção ou busca do documento (omissão provável, chave divergente, XML pendente).
"""
from __future__ import annotations

import calendar
import datetime as dt
from collections import Counter, defaultdict
from decimal import Decimal

NATUREZAS = {
    'esperado': 'Não é erro',
    'conferir': 'Conferir',
    'acao': 'Ação / correção',
}
ATIVAS = {'00', '01', '06', '07', '08'}
SIT_ROTULO = {'01': 'extemporânea', '02': 'cancelada', '03': 'cancelada extemporânea', '04': 'denegada',
              '05': 'inutilizada', '06': 'complementar', '07': 'complementar extemporânea',
              '08': 'regime especial'}
# Séries 890 a 899 são reservadas à NF-e avulsa emitida pelo Fisco (portal da SEFAZ).
SERIES_AVULSA = range(890, 900)
CNPJ_SEFAZ = {'16907746000113': 'SEFAZ MG'}
CATEGORIAS_CANCELADAS = {'canceladas', 'denegadas', 'inutilizadas'}
CATEGORIAS_PENDENTES = {'aguardando': 'Aguardando download', 'boxe': 'Não enviadas ao BOX-e',
                        'nao_baixadas': 'Não serão baixadas'}
DIAS_FIM_DO_MES = 5
# Título do quadro por causa quando as notas do grupo têm textos diferentes (datas, números).
GERAL = {
    'fim_do_mes': 'Emitida nos últimos dias do mês — provável entrada na competência seguinte',
    'omissao': 'Omissão provável na Escrita Fiscal (emitida no início/meio do mês)',
    'chave_divergente': 'Mesma NF-e com chave diferente no Busca NF-e e no SPED',
    'situacao_especial': 'Situação especial no SPED (COD_SIT diferente de 00)',
    'duplicidade': 'Lançada mais de uma vez no SPED',
    'avulsa': 'NFA-e Avulsa SEFAZ (série 890 a 899)',
    'outra_listagem': 'Consta em outra listagem do Busca NF-e',
    'operacao_trocada': 'Operação do SPED diferente da listagem do Busca NF-e',
}  # últimos 5 dias do período (26 a 30/31): mercadoria possivelmente em trânsito

# O que fazer, por causa (quadro diagnóstico da tela e do Word).
ORIENTACAO = {
    'competencia_anterior': 'Nada a corrigir: a nota está no Busca NF-e do mês da emissão.',
    'emissao_propria': 'Nada a corrigir: confira no Busca NF-e > Saídas, se quiser confirmar.',
    'entrada_propria_em_saidas': 'Nada a corrigir.',
    'cancelada_busca': 'Não escriturar como ativa.',
    'fim_do_mes': 'Confirmar a data de entrada física; se for no mês seguinte, escriturar lá.',
    'avulsa': 'Conferir se foi lançada pelo produtor (CPF) ou por contranota própria.',
    'situacao_especial': 'Conferir a situação da nota na SEFAZ e o COD_SIT do lançamento.',
    'outra_listagem': 'Conferir operação e situação da nota.',
    'valor_divergente': 'Conferir o valor do lançamento com o XML.',
    'omissao': 'Importar o XML na Escrita Fiscal ou registrar o motivo (devolução, recusa).',
    'ausente_busca': 'Conferir a chave do lançamento e se a nota foi baixada no Busca NF-e.',
    'xml_pendente': 'Baixar o XML (manifestação/BOX-e) e importar na Escrita Fiscal.',
    'chave_divergente': 'Corrigir a chave do lançamento pela chave do XML.',
    'dv_invalido': 'Corrigir a chave do lançamento pela chave do XML.',
    'duplicidade': 'Excluir o lançamento repetido.',
    'operacao_trocada': 'Corrigir a operação (entrada/saída) do lançamento.',
    'cancelada_ativa': 'Ajustar o COD_SIT do lançamento para cancelada.',
    'competencia_posterior': 'Conferir a data de entrada e a chave do lançamento.',
    'emissao_propria_busca': 'Conferir se foi escriturada na outra operação.',
}


def dv_chave(chave43: str) -> str:
    """Dígito verificador da chave (módulo 11, pesos 2 a 9 da direita para a esquerda)."""
    soma = sum(int(d) * (2 + i % 8) for i, d in enumerate(reversed(chave43)))
    resto = soma % 11
    return '0' if resto < 2 else str(11 - resto)


def partes(chave: str) -> dict:
    return dict(uf=chave[0:2], aamm=chave[2:6], emitente=chave[6:20], modelo=chave[20:22],
                serie=int(chave[22:25]), numero=int(chave[25:34]), dv=chave[43])


def mes_br(aaaamm: str) -> str:
    return f'{aaaamm[5:7]}/{aaaamm[:4]}' if len(aaaamm) >= 7 else aaaamm


def data_br(iso: str) -> str:
    return f'{iso[8:10]}/{iso[5:7]}/{iso[:4]}' if len(iso) == 10 else iso


def _datas(texto: str) -> list:
    return [d for d in (texto or '').split(' / ') if len(d) == 10]


def _cnpj_fmt(c: str) -> str:
    return f'{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}' if len(c) == 14 else c


def _motivo(codigo, natureza, rotulo, titulo, explicacao):
    return dict(motivo_codigo=codigo, natureza=natureza, natureza_rotulo=NATUREZAS[natureza],
                motivo_rotulo=rotulo, motivo=titulo, explicacao=explicacao)


class Contexto:
    """Dados do confronto inteiro que cada nota precisa para ser explicada."""

    def __init__(self, cnpj, competencia, resultados, complementares=None, listagem=''):
        self.cnpj = cnpj
        self.competencia = competencia
        ano, mes = int(competencia[:4]), int(competencia[5:7])
        ultimo = calendar.monthrange(ano, mes)[1]
        self.inicio = dt.date(ano, mes, 1).isoformat()
        self.fim = dt.date(ano, mes, ultimo).isoformat()
        self.dia_fim_do_mes = ultimo - DIAS_FIM_DO_MES + 1
        self.mes_seguinte = (dt.date(ano, mes, ultimo) + dt.timedelta(days=1)).strftime('%Y-%m')
        self.listagem = listagem
        # chave -> [listagens] dos CSVs do Busca da outra operação (não entram no cruzamento)
        self.complementares = complementares or {}
        # (emitente, número) -> resultados ausentes de um lado, para achar chave digitada errada
        self.por_numero = defaultdict(list)
        for r in resultados:
            if r['grupo'] in ('busca', 'sped'):
                p = partes(r['chave'])
                self.por_numero[r['operacao'], p['emitente'], p['numero']].append(r)

    def par_divergente(self, r):
        p = partes(r['chave'])
        outro = 'sped' if r['grupo'] == 'busca' else 'busca'
        return next((o for o in self.por_numero.get((r['operacao'], p['emitente'], p['numero']), ())
                     if o['grupo'] == outro and o['chave'] != r['chave']), None)


def _avulsa(p):
    return p['serie'] in SERIES_AVULSA or p['emitente'] in CNPJ_SEFAZ


def _texto_complementar(ctx, chave):
    achados = ctx.complementares.get(chave, ())
    return '; '.join(achados)


def diagnosticar_sped(r, ctx, escrita):
    p = partes(r['chave'])
    sits = {e['situacao'] for e in escrita}
    emissao = r['emissao_sped'].split(' / ')[0] if r['emissao_sped'] else ''
    entrada = r['movimento'].split(' / ')[0] if r['movimento'] else ''
    aamm = f'20{p["aamm"][:2]}-{p["aamm"][2:]}'
    mes_emissao = emissao[:7] if emissao else aamm
    extra = _texto_complementar(ctx, r['chave'])

    canceladas = sits - ATIVAS
    if canceladas:
        cod = sorted(canceladas)[0]
        return _motivo('situacao_especial', 'conferir', f'COD_SIT {cod}',
                       f'Situação especial no SPED (COD_SIT {cod} – {SIT_ROTULO.get(cod, "não ativa")})',
                       'A NF-e está escriturada como não ativa. O CSV de NF-es Baixadas lista as notas '
                       'autorizadas; canceladas e denegadas ficam em listagens próprias do Busca NF-e. '
                       'Confira se a situação no ERP corresponde à da SEFAZ.'
                       + (f' Encontrada no Busca NF-e em: {extra}.' if extra else ''))
    if p['dv'] != dv_chave(r['chave'][:43]):
        return _motivo('dv_invalido', 'acao', 'Chave inválida',
                       'Chave com dígito verificador inválido',
                       f'O último dígito da chave ({p["dv"]}) não confere com o cálculo módulo 11 '
                       f'({dv_chave(r["chave"][:43])}). A chave foi digitada errada no lançamento: '
                       'corrija pela chave do XML ou do DANFE.')
    par = ctx.par_divergente(r)
    if par:
        return _motivo('chave_divergente', 'acao', 'Chave divergente',
                       f'Chave divergente da NF-e nº {p["numero"]} no Busca NF-e',
                       f'O Busca NF-e tem a mesma NF-e (emitente {_cnpj_fmt(p["emitente"])}, nº {p["numero"]}) '
                       f'com outra chave: {par["chave"]}. Provável erro de digitação da chave no lançamento.')
    if len(escrita) > 1:
        return _motivo('duplicidade', 'acao', 'Duplicidade',
                       f'Lançada {len(escrita)} vezes no SPED',
                       'A mesma chave aparece em mais de um C100. Confira se não houve lançamento em duplicidade.')
    # Nas saídas a empresa é sempre a emitente; só na entrada a emissão própria explica a ausência.
    if r['operacao'] == 'Entrada' and (p['emitente'] == ctx.cnpj or '0' in {e.get('emitente') for e in escrita}):
        confirmado = (f' Confirmado: consta no Busca NF-e em {extra}.' if extra else
                      ' Para confirmar, envie também o CSV de NF-es Baixadas de Saídas.')
        return _motivo('emissao_propria', 'esperado', 'Emissão própria',
                       'Entrada de emissão própria (IND_EMIT = 0)',
                       f'O emitente da chave ({_cnpj_fmt(p["emitente"])}) é a própria empresa: nota emitida '
                       'por ela (devolução, ajuste ou compra de produtor). No Busca NF-e as notas de emissão '
                       'própria ficam em Saídas, não em Entradas. Não é erro.' + confirmado)
    if mes_emissao < ctx.competencia:
        quando = f'DT_DOC {data_br(emissao)}' if emissao else f'AAMM da chave {p["aamm"]}'
        return _motivo('competencia_anterior', 'esperado', f'Emitida em {mes_br(mes_emissao)}',
                       f'Emitida em {mes_br(mes_emissao)} com entrada em {mes_br(entrada[:7] or ctx.competencia)}',
                       f'{quando}; DT_E_S {data_br(entrada) or "—"}. O Busca NF-e filtra pela data de emissão '
                       f'({data_br(ctx.inicio)} a {data_br(ctx.fim)}), enquanto o SPED escritura pela data de '
                       'entrada (DT_E_S). Não é erro: no Busca NF-e a nota está no período da emissão.')
    if mes_emissao > ctx.competencia:
        return _motivo('competencia_posterior', 'acao', f'Emitida em {mes_br(mes_emissao)}',
                       f'Emitida em {mes_br(mes_emissao)}, depois da competência',
                       f'A emissão ({data_br(emissao) or "AAMM " + p["aamm"]}) é posterior ao período '
                       f'{data_br(ctx.inicio)} a {data_br(ctx.fim)}. Confira a data de entrada e a chave.')
    if _avulsa(p):
        produtor = ', '.join(sorted({f'{nome} ({"CPF " + cpf if cpf else _cnpj_fmt(cnpj)})'
                                     for e in escrita for cnpj, cpf, nome in e.get('participantes', ()) if nome}))
        return _motivo('avulsa', 'conferir', 'NFA-e SEFAZ',
                       'NFA-e Avulsa SEFAZ / Produtor Rural (CPF)',
                       f'Série {p["serie"]} (890 a 899 = NF-e avulsa do Fisco), emitente da chave '
                       f'{_cnpj_fmt(p["emitente"])}{" – " + CNPJ_SEFAZ[p["emitente"]] if p["emitente"] in CNPJ_SEFAZ else ""}'
                       f'{"; participante no SPED: " + produtor if produtor else ""}. A nota é emitida pelo portal '
                       'da SEFAZ e vinculada ao CPF do produtor no SPED; no Busca NF-e pode estar sob o CNPJ da '
                       'SEFAZ ou em outra listagem.' + (f' Encontrada em: {extra}.' if extra else ''))
    especiais = sits - {'00'}
    if especiais:
        cod = sorted(especiais)[0]
        return _motivo('situacao_especial', 'conferir', f'COD_SIT {cod}',
                       f'Situação especial no SPED (COD_SIT {cod} – {SIT_ROTULO.get(cod, "")})',
                       'Documento escriturado com situação diferente de regular (00). Confira se a listagem do '
                       'Busca NF-e enviada cobre esse tipo de documento.')
    if extra:
        return _motivo('outra_listagem', 'conferir', 'Outra listagem',
                       f'Consta no Busca NF-e em {extra}',
                       f'A chave não está no CSV de {ctx.listagem or "NF-es Baixadas"}, mas aparece em {extra}. '
                       'Confira a operação (entrada/saída) e a situação da nota.')
    return _motivo('ausente_busca', 'acao', 'Ausente no Busca',
                   'Emitida na competência, ausente no CSV de Entradas' if r['operacao'] == 'Entrada'
                   else 'Emitida na competência, ausente no CSV de Saídas',
                   f'Emissão {data_br(emissao) or "AAMM " + p["aamm"]}, dentro do período, e a chave não está no '
                   'Busca NF-e. Verifique se foi lançada manualmente com chave incorreta, se é nota de devolução/'
                   'saída ou se faltou baixar/filtrar no Busca NF-e (Aguardando download, BOX-e, manifestação).')


def diagnosticar_busca(r, ctx, busca):
    p = partes(r['chave'])
    cats = {b['status'] for b in busca}
    emissao = r['emissao'].split(' / ')[0] if r['emissao'] else ''
    aamm = f'20{p["aamm"][:2]}-{p["aamm"][2:]}'
    extra = _texto_complementar(ctx, r['chave'])

    if cats and cats <= CATEGORIAS_CANCELADAS:
        return _motivo('cancelada_busca', 'esperado', 'Cancelada',
                       'Consta como cancelada/denegada no Busca NF-e',
                       'A nota só aparece nas listagens de canceladas, denegadas ou inutilizadas do Busca NF-e '
                       'e não está no SPED. Não deve ser escriturada como ativa.')
    par = ctx.par_divergente(r)
    if par:
        return _motivo('chave_divergente', 'acao', 'Chave divergente',
                       f'NF-e nº {p["numero"]} escriturada com outra chave',
                       f'O SPED tem a mesma NF-e (emitente {_cnpj_fmt(p["emitente"])}, nº {p["numero"]}) com a '
                       f'chave {par["chave"]}. Corrija a chave do lançamento pela chave do XML.')
    if cats and cats <= set(CATEGORIAS_PENDENTES):
        rotulos = ', '.join(CATEGORIAS_PENDENTES[c] for c in sorted(cats))
        return _motivo('xml_pendente', 'acao', 'XML pendente',
                       'XML pendente de download / manifestação no ERP',
                       f'A nota existe na SEFAZ ({rotulos}), mas o XML ainda não foi baixado para importação '
                       'na Escrita Fiscal.')
    if r['operacao'] == 'Entrada' and p['emitente'] == ctx.cnpj:
        return _motivo('emissao_propria_busca', 'conferir', 'Emissão própria',
                       'NF-e emitida pela própria empresa',
                       'O emitente da chave é a própria empresa. Confira se a nota foi escriturada na outra '
                       'operação (entrada própria × saída) ou se ainda falta lançar.')
    if _avulsa(p):
        return _motivo('avulsa', 'conferir', 'NFA-e SEFAZ',
                       f'NFA-e Avulsa SEFAZ (Série {p["serie"]})',
                       f'Emitente da chave {_cnpj_fmt(p["emitente"])}'
                       f'{" – " + CNPJ_SEFAZ[p["emitente"]] if p["emitente"] in CNPJ_SEFAZ else ""}. '
                       'Verifique se foi escriturada via contranota própria (IND_EMIT = 0) ou com o produtor '
                       'como participante, ou se ainda não foi lançada.')
    if extra:
        return _motivo('outra_listagem', 'conferir', 'Outra listagem',
                       f'Também consta no Busca NF-e em {extra}',
                       'A chave aparece em outra listagem do Busca NF-e enviada. Confira a operação e a situação.')
    if not emissao:
        return _motivo('omissao', 'acao', 'Possível omissão',
                       'Omissão provável na Escrita Fiscal',
                       f'AAMM da chave {p["aamm"]} ({mes_br(aamm)}). A nota não está no SPED: verifique se '
                       'o XML não foi importado, se foi lançada sem chave/com chave errada ou se houve devolução/'
                       'recusa.')
    if emissao[:7] == ctx.competencia and int(emissao[8:10]) >= ctx.dia_fim_do_mes:
        return _motivo('fim_do_mes', 'conferir', 'Fim do mês / Trânsito',
                       f'Emitida no fim do mês ({data_br(emissao)[:5]}) — Provável entrada em {mes_br(ctx.mes_seguinte)}',
                       'Mercadoria possivelmente chegou após o fechamento. Confirme se a entrada física ocorreu '
                       f'em {mes_br(ctx.mes_seguinte)} (será escriturada na próxima competência) ou se o XML ficou '
                       'sem importar.')
    return _motivo('omissao', 'acao', 'Possível omissão',
                   'Omissão provável na Escrita Fiscal (emitida no início/meio do mês)',
                   f'Emitida em {data_br(emissao)}: a nota já deveria ter dado entrada na competência. Verifique '
                   'se o XML não foi importado, se foi lançada sem chave/com chave errada ou se houve devolução/'
                   'recusa.')


def _valor(v):
    try:
        return Decimal(v)
    except Exception:
        return None


def diagnosticar_bateu(r, ctx, busca, escrita):
    """Notas que bateram pela chave, mas com algo que o cruzamento sozinho esconderia."""
    ops_sped = {e['operacao'] for e in escrita}
    cats = {b['status'] for b in busca}
    sits = {e['situacao'] for e in escrita}
    p = partes(r['chave'])
    if r['operacao'] not in ops_sped:
        if p['emitente'] == ctx.cnpj and r['operacao'] == 'Saída' and ops_sped == {'Entrada'}:
            return _motivo('entrada_propria_em_saidas', 'esperado', 'Entrada própria',
                           'Entrada de emissão própria listada em Saídas no Busca NF-e',
                           'A empresa emitiu a nota de entrada (IND_EMIT = 0); o Busca NF-e lista as notas emitidas '
                           'pela empresa em Saídas. Não é erro.')
        return _motivo('operacao_trocada', 'acao', 'Operação trocada',
                       f'No Busca NF-e é {r["operacao"]}, no SPED é {", ".join(sorted(ops_sped))}',
                       'A chave bateu, mas a operação (IND_OPER) do lançamento é diferente da listagem do '
                       'Busca NF-e. Confira se a nota foi lançada como entrada/saída corretamente.')
    if cats and cats <= CATEGORIAS_CANCELADAS and sits & ATIVAS:
        return _motivo('cancelada_ativa', 'acao', 'Cancelada no Busca',
                       'Consta como cancelada no Busca NF-e, ativa no SPED',
                       'A nota está em canceladas/denegadas no Busca NF-e, mas foi escriturada como regular. '
                       'Confira a situação na SEFAZ e ajuste o COD_SIT.')
    if len(escrita) > 1:
        return _motivo('duplicidade', 'acao', 'Duplicidade', f'Lançada {len(escrita)} vezes no SPED',
                       'A mesma chave aparece em mais de um C100. Confira se não houve lançamento em duplicidade.')
    vb = [x for x in map(_valor, r['valor_busca'].split(' / ')) if x is not None] if r['valor_busca'] else []
    ve = [x for x in map(_valor, r['valor_escrita'].split(' / ')) if x is not None] if r['valor_escrita'] else []
    if vb and ve and all(abs(a - b) > Decimal('0.02') for a in vb for b in ve):
        return _motivo('valor_divergente', 'conferir', 'Valor divergente',
                       'Valor do SPED diferente do Busca NF-e/XML',
                       f'Busca/XML {r["valor_busca"]} × VL_DOC {r["valor_escrita"]} (tolerância R$ 0,02).')
    return None


def diagnosticar(resultados, pares, ctx):
    """Preenche motivo/explicação em cada resultado; `pares` = {id(resultado): (busca, escrita)}."""
    for r in resultados:
        busca, escrita = pares[id(r)]
        if r['grupo'] == 'sped':
            d = diagnosticar_sped(r, ctx, escrita)
        elif r['grupo'] == 'busca':
            d = diagnosticar_busca(r, ctx, busca)
        else:
            d = diagnosticar_bateu(r, ctx, busca, escrita)
        r.update(d or dict(motivo_codigo='', natureza='', natureza_rotulo='', motivo_rotulo='', motivo='',
                           explicacao=''))


def quadro(resultados):
    """Quadro diagnóstico por causa: [(operação, grupo, natureza, motivo_rotulo, motivo exemplo, qtd)]."""
    cont = Counter()
    titulos = defaultdict(set)
    codigo = {}
    for r in resultados:
        if not r.get('motivo_codigo'):
            continue
        k = (r['operacao'], r['grupo'], r['natureza'], r['motivo_rotulo'])
        cont[k] += 1
        titulos[k].add(r['motivo'])
        codigo[k] = r['motivo_codigo']
    exemplo = {k: next(iter(v)) if len(v) == 1 else GERAL.get(codigo[k], k[3]) for k, v in titulos.items()}
    ordem = {'acao': 0, 'conferir': 1, 'esperado': 2}
    grupos = {'busca': 0, 'sped': 1, 'bateu': 2}
    return [dict(operacao=k[0], grupo=k[1], natureza=k[2], natureza_rotulo=NATUREZAS[k[2]], motivo_rotulo=k[3],
                 motivo=exemplo[k], orientacao=ORIENTACAO.get(codigo[k], ''), quantidade=n)
            for k, n in sorted(cont.items(), key=lambda i: (i[0][0], grupos[i[0][1]], ordem[i[0][2]], -i[1]))]
