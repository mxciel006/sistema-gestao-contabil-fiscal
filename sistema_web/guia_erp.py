"""Guia "Como baixar os arquivos do ERP" (tela /como-baixar).

Guia de exportação dos relatórios usados pela Conciliação de Despesas. Módulo só de conteúdo: não lê nem grava nada e
não interfere no motor despesas_auto. Os caminhos de menu são de EXEMPLO: ajuste ao ERP contábil em uso.

Marcação: CONFIRMADO = descrito na documentação do ERP; VALIDAR = pode variar conforme versão/licença/perfil.
"""
from __future__ import annotations

# Caminho do relatório "LANÇAMENTOS" no menu do ERP (exemplo). None = a tela mostra "a confirmar pela equipe".
CAMINHO_LANCAMENTOS = "Relatórios > Acompanhamentos > Lançamentos"

FONTE = ("Guia de exemplo, baseado em documentação genérica de ERP contábil. Nomes de campos e opções podem variar conforme versão, licença "
         "e perfil de usuário.")

P, PASSOS, LISTA, CAMINHO, DICA, ATENCAO, DESPESAS9, TABELA, CHECK = (
    "p", "passos", "lista", "caminho", "dica", "atencao", "despesas9", "tabela", "check")
CONFIRMADO, VALIDAR = "CONFIRMADO", "VALIDAR NA INSTALAÇÃO"

ABAS = [
    {"id": "preparacao", "titulo": "Preparação", "secoes": [
        {"titulo": "O que o sistema Despesas precisa", "blocos": [
            (TABELA, (["Relatório", "Módulo do ERP", "Quando enviar"], [
                ["Balancete", "Contabilidade", "Obrigatório no 1º uso da empresa (é dele que vem o plano de "
                                               "contas); depois, recomendado todo mês."],
                ["Acompanhamento de Entradas", "Escrita Fiscal", "Recomendado todo mês (notas já escrituradas "
                                                                 "no Fiscal, CNPJ dos fornecedores)."],
                ["Lançamentos", "Contabilidade", "Todo mês. Sem a planilha Despesas da equipe, é dele que a "
                                                 "Despesas é montada."],
            ])),
            (DESPESAS9, "Salve os relatórios em Excel (Salvar como Excel). O sistema aceita .xls, .xlsx, .xlsm, "
                        ".xlsb, .ods, .csv e .txt; PDF não é lido. O nome do arquivo não importa: o tipo é "
                        "reconhecido pelo conteúdo."),
        ]},
        {"titulo": "Antes de emitir qualquer relatório", "blocos": [
            (PASSOS, [
                "Abra o módulo certo: Contabilidade (Balancete e Lançamentos) ou Escrita Fiscal (Entradas).",
                "Confirme a empresa ativa (razão social/CNPJ) e, quando houver, a filial. Confira o período "
                "inicial e final, inclusive o ano e a competência.",
                "Não confunda data de emissão do relatório com o período de movimentação.",
                "Antes de usar, confira uma amostra de lançamentos/documentos e compare os totais com relatórios "
                "de controle ou de apuração.",
            ]),
        ]},
        {"titulo": "Salvar o relatório pelo visualizador", "status": CONFIRMADO, "blocos": [
            (PASSOS, [
                "Gere o relatório e aguarde a pré-visualização.",
                "Para Excel: clique em Salvar como Excel, escolha a pasta, informe o nome e clique em Salvar.",
                "Para PDF (arquivo/evidência): clique em Salvar em PDF, escolha a pasta, informe o nome e clique "
                "em Salvar.",
                "Outros formatos: use o ícone Salvar do visualizador, escolha pasta/arquivo pelo botão [...] e "
                "veja os formatos oferecidos (Excel comum/com cabeçalho, texto, visualizador Windows ou tabela HTML).",
                "Abra o arquivo salvo e confira páginas, registros, período, totais e acentuação.",
            ]),
            (DICA, "Para mudar a abertura automática do arquivo depois de salvar: Controle > Preferências do "
                   "Usuário > Configurar Emissão de Relatórios. No ERP Web, o Excel pode precisar ser aberto "
                   "manualmente depois de gravado."),
            (TABELA, (["Formato", "Uso recomendado", "Ressalva"], [
                ["Excel (.xlsx)", "Filtros, comparação, análise e o envio ao sistema.",
                 "A exportação visual pode ter células mescladas."],
                ["PDF", "Arquivo, impressão, revisão visual, evidência de fechamento.",
                 "Não serve para cruzamentos automáticos (o sistema não lê PDF)."],
                ["Texto / HTML", "Intercâmbio ou tratamento de dados.",
                 "Teste separadores, cabeçalhos, datas e valores."],
                ["CSV", "Importação em planilhas e conciliações.",
                 "CSV nativo não confirmado para todos os relatórios; prefira Excel."],
            ])),
        ]},
    ]},
    {"id": "balancete", "titulo": "Balancete", "modulo": "Contabilidade", "caminho": "Relatórios > Balancete",
     "secoes": [
        {"titulo": "Emissão passo a passo", "status": CONFIRMADO, "blocos": [
            (CAMINHO, "Relatórios > Balancete"),
            (PASSOS, [
                "No módulo Contabilidade, confira a empresa/filial ativa e o período.",
                "Acesse Relatórios > Balancete.",
                "Na guia Geral, informe Data Inicial e Data Final.",
                "Em Informações do livro, preencha os campos de identificação exigidos.",
                "No quadro Imprimir plano, escolha todas as contas (ou grupo/conta específico). Para fechamento "
                "geral, evite reduzir o universo de contas sem registrar a restrição.",
                "No quadro Modelo, escolha a apresentação; revise as guias Imprimir, Ordem e Contas.",
                "Para ordenar por descrição, use a opção da guia Ordem e o botão Incluir para informar grupos. "
                "Para faixa de contas, use Código ou Classificação e os limites, quando aparecerem.",
                "Clique em OK. Confira nome da empresa, período, saldos iniciais, débitos, créditos e saldos.",
                "Salve em Excel (para o sistema) e, se quiser guardar evidência, também em PDF.",
            ]),
            (DESPESAS9, "Para o sistema, emita com todas as contas: é do Balancete que o sistema tira o plano "
                        "de contas (código reduzido, classificação e descrição). Conta que não aparece no "
                        "Balancete não pode ser usada no De-Para."),
        ]},
        {"titulo": "Parametrizações e pontos de decisão", "status": VALIDAR, "blocos": [
            (LISTA, [
                "Sintético/analítico: o recorte é definido no quadro de impressão do plano e no modelo; não foi "
                "confirmado um botão universal com esse nome.",
                "Contas sem movimento/zeradas: veja as opções da janela e faça uma emissão-teste; a caixa pode não "
                "existir em todas as versões.",
                "Resumo por grupo: há a opção Emitir resumo no final.",
                "Zeramento: use Desconsiderar zeramento só quando precisar do resultado antes do encerramento.",
                "Assinaturas: Controle > Parâmetros > Assinaturas > Relatórios (contador, sócio, responsável "
                "legal). Emita uma página de prova para conferir.",
            ]),
            (ATENCAO, "No Balancete, clicar no código de uma conta pode abrir o Razão daquela conta. A opção "
                      "Consolidar Empresas... gera valores somados num único relatório, não um arquivo por empresa."),
        ]},
    ]},
    {"id": "entradas", "titulo": "Entradas", "modulo": "Escrita Fiscal",
     "caminho": "Relatórios > Acompanhamentos > Entradas", "secoes": [
        {"titulo": "Acompanhamento de Entradas passo a passo", "status": CONFIRMADO, "blocos": [
            (CAMINHO, "Relatórios > Acompanhamentos > Entradas"),
            (PASSOS, [
                "No módulo Escrita Fiscal, confirme a empresa ativa e eventuais filiais.",
                "Acesse Relatórios > Acompanhamentos > Entradas. Se a instalação mostrar o agrupamento "
                "Entradas/Saídas, selecione Entradas.",
                "No quadro Período, preencha as datas de início e término.",
                "Escolha a Ordem adequada à conferência (por exemplo, Fornecedor ou CFOP, quando aparecerem). "
                "Para conferência detalhada, o POP indica o Modelo 2, quando disponível.",
                "Clique em OK. Confira datas, fornecedor, número/série, CFOP, acumulador, valores e documentos "
                "de exceção.",
                "Salve em Excel (para o sistema) e, se quiser, em PDF para evidência.",
            ]),
            (DESPESAS9, "O sistema reconhece o arquivo pelo título \"ACOMPANHAMENTO DE ENTRADAS\". Se ele "
                        "aparecer como IGNORADO na tabela Arquivos reconhecidos, use o mesmo modelo de relatório "
                        "que a equipe já usava antes e exporte de novo."),
        ]},
        {"titulo": "Filtros fiscais: o que é confirmado e o que validar", "status": VALIDAR, "blocos": [
            (LISTA, [
                "Período: confirmado.",
                "CFOP: a ordenação por CFOP é documentada; o filtro por lista de CFOP deve ser conferido na janela.",
                "Situação autorizada/cancelada: não há chave universal confirmada no relatório de Entradas.",
                "Modelo NF-e/CT-e/NFS-e: confira Espécie/Modelo; serviços e transporte podem ter rotinas diferentes.",
            ]),
            (ATENCAO, "Não misture notas de entrada com NFS-e tomadas ou CT-e sem validar o modelo e o módulo. "
                      "O total contábil das entradas pode não coincidir com somas simples de impostos ou produtos."),
        ]},
    ]},
    {"id": "lancamentos", "titulo": "Lançamentos", "modulo": "Contabilidade", "caminho": None, "secoes": [
        {"titulo": "Relatório de Lançamentos passo a passo", "status": CONFIRMADO, "blocos": [
            (CAMINHO, None),  # usa CAMINHO_LANCAMENTOS
            (PASSOS, [
                "Acesse o módulo Contabilidade.",
                "Selecione a empresa desejada (confira razão social/CNPJ).",
                "Clique em Relatórios > Acompanhamentos > Lançamentos.",
                "Marque Data do lançamento e informe o período: o mês inteiro da competência.",
                "No quadro Modelo, selecione Lançamentos.",
                "Clique em OK para gerar o relatório.",
                "Na visualização, use Salvar como Excel (aba Preparação) e envie o arquivo em Nova execução.",
            ]),
            (DESPESAS9, "O sistema reconhece o arquivo pelo título \"LANÇAMENTOS\" e confere a leitura com o "
                        "rodapé do ERP: emita sem filtro de conta, senão a execução para com o aviso de "
                        "relatório incompleto ou filtrado."),
            (ATENCAO, "Diário, Razão e a tela de Consulta de lançamentos não substituem este relatório. Se o arquivo "
                      "enviado aparecer como IGNORADO em Arquivos reconhecidos, ele não é o relatório certo."),
            (P, "Fonte: Central de Soluções do ERP, \"Como emitir relatório com o total de lançamentos "
                "contábeis?\" (código 1827), informado pela equipe."),
        ]},
        {"titulo": "Para consulta: Livro Diário", "status": CONFIRMADO, "blocos": [
            (CAMINHO, "Relatórios > Diário"),
            (PASSOS, [
                "Informe Data Inicial e Data Final e preencha Informações do Livro.",
                "Marque Imprimir número e escolha Lançamento ou Lote (referência rastreável).",
                "Revise Opções e a guia Contas; para base completa, não filtre contas.",
                "Clique em OK, confira débitos, créditos, sequência de lotes e histórico, e salve PDF/Excel.",
            ]),
        ]},
        {"titulo": "Para consulta: Livro Razão", "status": CONFIRMADO, "blocos": [
            (CAMINHO, "Relatórios > Razão"),
            (PASSOS, [
                "Informe o período e, em Ordem das contas contábeis, escolha Classificação, Código ou Descrição.",
                "Marque Imprimir número e escolha Lançamento ou Lote.",
                "Para uma única conta, marque Selecionar conta para emissão; senão, não ative filtro.",
                "Clique em OK e salve PDF/Excel.",
            ]),
        ]},
        {"titulo": "Para consulta: Consulta de lançamentos", "status": CONFIRMADO, "blocos": [
            (CAMINHO, "Movimentos > Consulta e Lançamentos"),
            (PASSOS, [
                "Na guia Geral, escolha Período Inicial e Final; se precisar, informe Conta, Filial e Histórico "
                "(o histórico pode ser parcial).",
                "Clique em Listar, selecione uma linha para ver o lançamento e use Busca avançada... para refinar.",
                "Anote o número do lote e a data para localizar no Diário/Razão.",
            ]),
            (ATENCAO, "Essa tela serve para pesquisa: não foi comprovada exportação completa em tabela a partir dela. "
                      "Também não foi confirmado que Utilitários > Exportação > Lançamentos Contábeis exporte toda a "
                      "escrituração."),
        ]},
    ]},
    {"id": "problemas", "titulo": "Problemas e checklist", "secoes": [
        {"titulo": "Diagnóstico por sintoma (no ERP)", "blocos": [
            (TABELA, (["Sintoma", "O que verificar"], [
                ["Relatório vazio", "Empresa/filial, período, se há lançamentos, tipo/modelo do relatório, filtro "
                                    "restritivo de conta/CFOP/acumulador."],
                ["Valor ou saldo inesperado", "Movimentos após o fechamento, integração/zeramento, filiais somadas, "
                                              "datas e contas incluídas; compare Diário, Razão e Balancete."],
                ["PDF diferente do Excel", "Modelo e opções usados, quebra de página, células mescladas, subtotais "
                                           "e cabeçalho; confira os totais."],
                ["Arquivo não encontrado", "Pasta de destino, nome, permissão, disco do ERP Web, caminho "
                                           "mapeado; salve de novo e reabra."],
                ["Falta conta no Balancete", "Imprimir plano, guias Imprimir/Contas/Ordem, contas zeradas e "
                                             "regras de zeramento."],
                ["Entradas sem nota", "Origem da importação, competência, documento cancelado, espécie/modelo."],
            ])),
        ]},
        {"titulo": "Ao enviar para o sistema Despesas", "blocos": [
            (TABELA, (["O que aparece no sistema", "O que fazer"], [
                ["Arquivo como IGNORADO em Arquivos reconhecidos", "Não é um dos relatórios esperados (ou está fora "
                 "do layout). Confira o relatório nesta página e exporte de novo."],
                ["\"o arquivo é um HTML salvo com extensão .xls\"", "Abra o arquivo no Excel, use Salvar como "
                 ".xlsx e envie de novo."],
                ["\"leitura não bate com o rodapé do ERP\"", "O relatório veio incompleto ou com filtro. "
                 "Emita de novo sem filtro, com o período inteiro."],
                ["Empresa ou competência errada na análise", "Confira empresa ativa e período no ERP antes de "
                 "emitir (aba Preparação)."],
                ["\"Plano de contas indisponível\"", "Inclua o Balancete da empresa no envio."],
            ])),
        ]},
        {"titulo": "Checklist antes de enviar", "blocos": [
            (CHECK, [
                "Empresa/CNPJ e filial corretos.",
                "Módulo correto (Contabilidade ou Escrita Fiscal).",
                "Período = mês inteiro da competência.",
                "Sem filtros que reduzam contas ou documentos.",
                "Totais conferidos com o relatório na tela.",
                "Arquivo salvo em Excel, abre normalmente e sem perda de dados.",
                "Os três relatórios do mês salvos: Balancete, Acompanhamento de Entradas e Lançamentos.",
            ]),
        ]},
    ]},
]

IDS = [a["id"] for a in ABAS]


def aba(ident: str) -> dict:
    return next((a for a in ABAS if a["id"] == ident), ABAS[0])
