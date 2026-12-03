"""Tutorial do módulo Conciliação de Despesas: mesmo conteúdo na página Ajuda e no PDF (substitui o tutorial antigo do .exe).
Acesso com login individual, linhas e conciliação."""
from __future__ import annotations

import datetime as dt
import io

P, LISTA, PASSOS, NOTA = "p", "lista", "passos", "nota"

SECOES = [
    {"titulo": "O que o sistema faz", "blocos": [
        (P, "Monta ou preenche a planilha Despesas da empresa a partir dos relatórios do ERP contábil "
            "(Lançamentos, Balancete e Entradas). O que não existe nesses relatórios fica em branco."),
        (LISTA, [
            "Com a planilha Despesas preenchida pela equipe: o sistema preenche DÉBITO/CRÉDITO e separa o que "
            "deve ser importado do que deve ficar segregado (já lançado, NF já escriturada no Fiscal, sem conta...).",
            "Sem a planilha Despesas (de out/2026 em diante): a Despesas é montada só com os relatórios do ERP, "
            "com DÉBITO/CRÉDITO preenchidos.",
        ]),
        (P, "O modo é escolhido sozinho, conforme os arquivos enviados."),
    ]},
    {"titulo": "Como acessar", "blocos": [
        (LISTA, [
            "Abra o endereço do sistema no navegador (na instalação local: http://localhost:8000).",
            "Entre com o seu usuário e a sua senha. Tudo o que você fizer fica registrado com o seu nome.",
            "O módulo Conciliação de Despesas é exclusivo do Admin: para colaboradores ele não aparece no menu.",
            "Depois de 60 minutos sem uso (ou 10 horas no total) é preciso entrar de novo.",
        ]),
    ]},
    {"titulo": "Rotina do mês", "blocos": [
        (PASSOS, [
            "No ERP, exporte os relatórios do mês: Lançamentos, Balancete e Acompanhamento de Entradas.",
            "No sistema, clique em Nova execução e selecione (ou arraste) os arquivos de uma vez. Se houver a "
            "planilha Despesas preenchida pela equipe, envie junto. O nome dos arquivos não importa: o tipo é "
            "reconhecido pelo conteúdo.",
            "Clique em Enviar e analisar. Confira a tabela Arquivos reconhecidos (tipo, empresa e período de cada um).",
            "Confira a empresa e marque as competências. As regras já vêm marcadas como o padrão da equipe.",
            "Clique em Gerar Despesas. A página se atualiza sozinha; pode fechar e voltar depois pelo Histórico.",
            "Ao concluir, confira os números (linhas, importar, segregadas, batimento) e os avisos.",
            "Abra Ver conferência para revisar os itens (filtre Status = REVISAR) e baixe a Conferência em PDF se precisar.",
            "Baixe os arquivos (um a um ou Baixar tudo .zip) e importe a planilha Despesas no ERP.",
        ]),
        (NOTA, "No primeiro uso de uma empresa o Balancete é obrigatório (é dele que vem o plano de contas)."),
    ]},
    {"titulo": "Entendendo o resultado", "blocos": [
        (LISTA, [
            "Para importar: parcelas que vão para a planilha de importação.",
            "Segregadas: parcelas que NÃO devem ser importadas, com o motivo (já lançada na contabilidade, NF já "
            "escriturada nas Entradas, outra competência, sem conta definida...). Ficam na planilha _SEGREGADOS.",
            "Batimento: total das parcelas = total para importar + total segregado. Tem que dar OK.",
            "Contas OK: definidas com alta confiança. REVISAR: sugestão (células em laranja na planilha; o "
            "comentário da célula explica a origem). PENDENTE: sem conta (vai para as segregadas).",
            "Diferenças de até R$ 0,02 são tratadas como arredondamento.",
        ]),
    ]},
    {"titulo": "Reprocessar uma competência", "blocos": [
        (P, "Basta fazer uma nova execução com os arquivos corrigidos. O sistema avisa que a competência já foi "
            "processada e gera uma nova versão (v2, v3...). Nada é apagado: a versão anterior continua no Histórico, "
            "marcada como substituída, com todos os arquivos para download."),
    ]},
    {"titulo": "Linhas, baixas e conciliação bancária", "blocos": [
        (P, "Cada execução grava as linhas da Despesas no banco do sistema. Em Conciliação de Despesas:"),
        (LISTA, [
            "Linhas e baixas: filtros por competência, fornecedor, natureza e situação; totais Provisionado, Pago e "
            "Pendente; origem de cada linha (arquivo e lançamento do ERP).",
            "Reenviar os mesmos arquivos não duplica: o sistema mostra quantas linhas são novas, atualizadas ou "
            "mantidas, e as baixas já feitas são preservadas.",
            "Movimento bancário: envie a planilha do sistema financeiro da empresa. Só os pagamentos conciliam; os "
            "recebimentos ficam como ignorados e as linhas repetidas são descartadas.",
            "Conciliação automática: mesmo número do título, ou mesmo fornecedor e valor, até 3 dias úteis do "
            "vencimento e R$ 0,05 de diferença (ajustável). Título igual com valor diferente vira divergente.",
            "Vínculo manual: em uma saída sem despesa, clique em Vincular na despesa certa. Vínculo manual nunca é "
            "desfeito pela conciliação automática.",
            "O pagamento só marca a despesa como paga; não gera lançamento contábil.",
            "Regras de histórico: padronizam a descrição e a categoria dos lançamentos e do movimento.",
            "Competência fechada: bloqueia nova execução, importação e vínculos. Reabrir exige motivo.",
            "Exportar Excel: planilha no layout da Despesas com as abas Totais e Exceções.",
        ]),
    ]},
    {"titulo": "De-Para manual", "blocos": [
        (P, "No menu De-Para ficam as regras fixas da equipe, que têm prioridade sobre o que a automação aprende:"),
        (LISTA, [
            "Fornecedor → conta CRÉDITO (pelo CNPJ/CPF).",
            "Natureza → conta DÉBITO (para qualquer fornecedor ou só para um CNPJ).",
        ]),
        (P, "A conta precisa existir no plano de contas e ser analítica. Cada alteração vale a partir da próxima "
            "execução e fica no histórico (quem, quando, antes e depois). A automação só aprende com informação "
            "validada (contas digitadas pela equipe e lançamentos já contabilizados), nunca com as próprias sugestões."),
    ]},
    {"titulo": "Histórico, log de acessos e auditoria", "blocos": [
        (LISTA, [
            "Histórico: todas as execuções e a versão vigente de cada competência.",
            "Cada execução tem a trilha de auditoria: quem enviou, quem gerou, quando terminou e cada download.",
            "Cada arquivo enviado ou gerado tem uma impressão digital (SHA-256) que prova qual arquivo foi usado.",
            "Log de acessos (só o Admin): entradas, saídas, abas acessadas e ações, com usuário, departamento, IP "
            "e computador. Pode ser filtrado e baixado em CSV. Nenhum desses registros pode ser apagado pelo sistema.",
        ]),
    ]},
    {"titulo": "Usuário e senha", "blocos": [
        (LISTA, [
            "Cada pessoa entra com o próprio usuário e senha e vê só o próprio departamento; o Admin vê todos.",
            "Trocar a própria senha: menu do avatar (canto superior direito) > Minha senha.",
            "Esqueceu: peça ao Admin; ele gera uma senha temporária em Gerenciar Senhas e você cria a sua no 1º acesso.",
            "Admin esqueceu a senha: no PC servidor, dê dois cliques em Redefinir_Senha.bat.",
            "Depois de 5 senhas erradas seguidas, o computador fica bloqueado por 15 minutos.",
        ]),
    ]},
    {"titulo": "Servidor do sistema (Admin)", "blocos": [
        (LISTA, [
            "O servidor sobe com Iniciar_Sistema.bat (ou python -m sistema_web). Porta, pasta de dados e destino do "
            "backup vêm do arquivo .env (veja .env.example).",
            "Backup: automático a cada 24 horas na pasta configurada em SGCF_BACKUP_DESTINO (banco, base de "
            "conhecimento, execuções, anexos do Chat e NFs) e pelo botão Fazer backup agora em Configurações. Cada "
            "backup testa o restauro da cópia; o resultado aparece em Configurações.",
            "Guarde uma cópia da chave das senhas (Configurações > Baixar cópia da chave) num cofre de senhas.",
            "Base de conhecimento: pasta base do sistema no servidor.",
        ]),
    ]},
    {"titulo": "Problemas comuns", "blocos": [
        (LISTA, [
            "Ninguém abre o sistema: o servidor está ligado? Em outros PCs, ele precisa ouvir em SGCF_HOST=0.0.0.0 e a "
            "porta precisa estar liberada no firewall.",
            "Uma execução está usando a base desta empresa: aguarde a execução em andamento terminar.",
            "Execução interrompida: o sistema foi desligado durante o processamento. Gere de novo.",
            "Arquivo .xls que é na verdade HTML: abra no Excel, salve como .xlsx e envie de novo.",
            "Empresa errada ou várias empresas nos arquivos: escolha a empresa na tela; os relatórios de outro "
            "CNPJ são descartados e aparecem em Arquivos analisados na conferência.",
            "Detalhes técnicos de erros ficam em dados_sistema\\logs no servidor.",
        ]),
    ]},
]


def gerar_pdf(versao: str) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer
    from xml.sax.saxutils import escape

    marinho = colors.HexColor("#0B2545")
    est = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=est["Title"], textColor=marinho, fontSize=20, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=est["Heading2"], textColor=marinho, fontSize=13, spaceBefore=10, spaceAfter=4)
    txt = ParagraphStyle("t", parent=est["Normal"], fontSize=10, leading=13.5, spaceAfter=4)
    sub = ParagraphStyle("s", parent=txt, textColor=colors.HexColor("#5B6578"), fontSize=9)
    nota = ParagraphStyle("n", parent=txt, backColor=colors.HexColor("#FFF4D9"), borderPadding=5, spaceBefore=4)

    hist = [Paragraph("Conciliação de Despesas · Tutorial", h1),
            Paragraph(f"Conciliação de Despesas · versão do motor {escape(versao)} · {dt.date.today():%d/%m/%Y}", sub),
            Spacer(1, 4 * mm)]
    for s in SECOES:
        hist.append(Paragraph(escape(s["titulo"]), h2))
        for tipo, conteudo in s["blocos"]:
            if tipo == P:
                hist.append(Paragraph(escape(conteudo), txt))
            elif tipo == NOTA:
                hist.append(Paragraph(escape(conteudo), nota))
            else:
                itens = [ListItem(Paragraph(escape(i), txt), leftIndent=12) for i in conteudo]
                estilo = {"bulletType": "1"} if tipo == PASSOS else {"bulletType": "bullet", "start": "•"}
                hist.append(ListFlowable(itens, leftIndent=14, bulletFontSize=9, **estilo))

    def rodape(canvas, doc):
        canvas.saveState()
        canvas.setFillColor(marinho)
        canvas.rect(0, A4[1] - 6 * mm, A4[0], 6 * mm, fill=1, stroke=0)
        canvas.setFont("Helvetica", 7.5)
        canvas.setFillColor(colors.HexColor("#5B6578"))
        canvas.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Página {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm,
                      bottomMargin=16 * mm, title="Tutorial - Sistema Despesas",
                      author="Sistema").build(hist, onFirstPage=rodape, onLaterPages=rodape)
    return buf.getvalue()
