"""Automação de preenchimento da planilha Despesas (layout Despesas9) - Empresa Demo / Sistema.

Pacote dividido por responsabilidade:
    util              -> normalização de texto, CNPJ/CPF, NF, valores, datas e CSV com fallback de encoding
    leitores          -> leitura de .xls/.xlsx/.csv, detecção do tipo de arquivo e parsers de cada relatório
    base_conhecimento -> De-Para persistente por empresa (fornecedores, naturezas, bancos, contas)
    regras            -> motor de regras (DÉBITO/CRÉDITO), validações e cruzamentos de auditoria
    exportador        -> geração da Despesas9 pronta, do relatório de conferência e do log
    pipeline          -> orquestração ponta a ponta (usado pela interface e pela linha de comando)
"""

VERSAO = "2026.11"
