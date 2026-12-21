# Sistema de Gestão Contábil e Fiscal

[![testes](https://github.com/mxciel006/sistema-gestao-contabil-fiscal/actions/workflows/testes.yml/badge.svg)](https://github.com/mxciel006/sistema-gestao-contabil-fiscal/actions/workflows/testes.yml)

Intranet para escritórios de contabilidade: carteira de clientes por setor, esteiras de fechamento mensal com etapas,
agenda de vencimentos, **painel analítico contábil** (Razão, Balancete e extratos com KPIs, gráficos e alertas de
divergência), conciliação de despesas a partir de relatórios do ERP contábil, leitura de NF de serviços (XML, PDF e
OCR), calculadoras fiscais, confronto NF-e × EFD, DANFE em lote, chat interno e central de POPs.

Roda num único servidor Windows ou Linux da rede interna (Flask + waitress + SQLite), sem dependência de nuvem.

> Este repositório é uma versão de portfólio, descaracterizada. Todos os dados de demonstração (empresas, CNPJs,
> CPFs, sócios, usuários, plano de contas, lançamentos, extratos e POPs) são fictícios.

![Painel analítico (tema escuro)](docs/screenshots/01_analise_escuro.png)

---

## Arquitetura

```
┌───────────────────────────── navegador (HTML + CSS + JS sem framework, CSP restrita) ─────────────────────────────┐
│  telas Jinja2 · calculadoras no cliente (centavos inteiros) · gráficos Chart.js · polling do chat e presença       │
└───────────────────────────────────────────────────────┬───────────────────────────────────────────────────────────┘
                                                        │ HTTP (waitress, 8 threads)
┌───────────────────────────────────────────────────────▼───────────────────────────────────────────────────────────┐
│ sistema_web/app.py  (Flask, ~150 rotas)                                                                           │
│   before_request: sessão, CSRF, perfil ADMIN/COLABORADOR, departamento, carteira estrita, log de acesso            │
│   ├── domínio: carteira · tarefas · etapas · fechamento · agenda · pendencias_fiscal · retificacoes · lucros       │
│   ├── análise: analise_leitores (Razão/Balancete/OFX/CSV/XLSX) · analise (natureza, indicadores, alertas)        │
│   ├── documentos: nf_extrator (XML/pypdf/OCR) · nf_servicos · confronto_nfe · diagnostico_nfe · danfe_lote         │
│   ├── colaboração: chat · presenca · notificações · pops                                                         │
│   └── operação: execucoes (fila única) · trabalhos (2 processos p/ PDF/Excel/Word) · backup · cofre (Fernet)     │
├───────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ despesas_auto/  motor de conciliação (independente da web; também roda por CLI e Tkinter)                          │
│   leitores → identifica o relatório pelo conteúdo · regras → motor de contas · montador · pipeline · exportador   │
├───────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ SQLite (WAL) em dados_sistema/  · 33 migrações por PRAGMA user_version · tabelas de histórico somente-inclusão    │
│ base/<CNPJ>/  base de conhecimento por empresa (CSV): plano de contas, de-para manual, evidências aprendidas       │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

Decisões de engenharia:

- **Monólito modular, um processo web.** Estado em memória (presença, fila de execuções, cache de CNPJ) é seguro
  porque existe um único processo de servidor; o SQLite em modo WAL atende a concorrência de uma equipe de ~20
  pessoas. Trabalhos pesados (DANFE, Word/Excel) vão para 2 processos auxiliares e não disputam o servidor.
- **Migrações versionadas** (`db.MIGRACOES`, `PRAGMA user_version`), aplicadas uma única vez e em ordem.
- **Auditoria somente-inclusão**: log de acessos, eventos de tarefa, histórico de carteira, versões de POP e
  alterações de de-para não têm UPDATE/DELETE.
- **Dinheiro sem `float`**: centavos inteiros ou `Decimal` no motor, no banco (texto) e nas calculadoras JS.
- **Segurança**: Argon2id para senhas, CSRF em todo POST, cookie `HttpOnly` + `SameSite=Strict`, CSP sem script
  embutido, `X-Frame-Options: DENY`, bloqueio por tentativas, XML recusado com DTD/ENTITY, limites de upload e de
  descompactação, rotas classificadas (um teste falha se surgir rota sem classificação de acesso).
- **Concorrência otimista** na grade de NF de Serviços: versão por linha + assinatura do que foi exibido; conflito
  não grava e bloqueia a exportação.
- **Nada de float em CNPJ**: documento sempre texto, chave de NF-e validada como texto de 44 dígitos.
- **Importação idempotente e reversível** na Análise: cada registro tem chave estável (hash ou FITID do OFX), reenvio
  mescla sem duplicar e "desfazer" remove só o que aquela importação trouxe, restaurando saldos sobrescritos.

## Stack

| Camada | Tecnologia |
|---|---|
| Linguagem | Python 3.11+ |
| Web | Flask 3, Jinja2, waitress |
| Banco | SQLite (WAL) |
| Planilhas | python-calamine (leitura .xls/.xlsx/.ods), openpyxl (escrita) |
| Documentos | reportlab (PDF), python-docx (Word), pypdf + pypdfium2 + Tesseract (OCR), brazilfiscalreport (DANFE) |
| Segurança | argon2-cffi, cryptography (Fernet) |
| Front-end | HTML/CSS/JS puro (ES5 nas regras de cálculo, testadas também no Windows Script Host), Chart.js 4 (MIT, servido localmente) |
| Testes | pytest (~38 arquivos, banco temporário por teste) |

## Módulos

| Módulo | O que faz |
|---|---|
| **Análise (dashboard)** | Importa Razão, Balancete, extratos OFX/CSV/XLSX e movimento financeiro (vários arquivos por vez, tipo detectado pelo conteúdo, CNPJ conferido). Classifica a natureza das contas pelo plano, calcula receitas, custos, despesas, resultado, margem e saldo disponível, e mostra evolução mensal, entradas × saídas, composição por grupo e contas com mais movimento, com filtros por período, empresa, tipo e conta. Alertas: Balancete × Razão, Balancete que não fecha, extrato × Razão por mês e meses sem dado. Exporta gráficos em PNG e imprime/gera PDF. |
| **Usuários e acesso** | Login individual, perfis Admin/Colaborador por departamento (Contábil, Fiscal, DP), coordenadores, exclusão lógica restaurável, log de acessos. |
| **Empresas e carteira** | Cadastro importado do ERP, regime tributário, setores atendidos, responsável fixo por setor (histórico), desativação lógica. |
| **Tarefas e esteiras** | Modelos de obrigação × empresa × competência; etapas ordenadas, prazos em dia útil com feriados, revisão, devolução, "não se aplica" herdado, conclusão em lote pela agenda. |
| **Fechamento Fiscal** | Uma tarefa por empresa com as obrigações do perfil fiscal (UF, município, características) como etapas em ordem de vencimento; libera o Contábil. |
| **Pendência "Aguardando Fiscal"** | Contábil pede ação ao Fiscal nas etapas marcadas; trava a etapa até liberação/recusa; selos de situação; avisos por sino e chat. |
| **Alerta de retificação** | Fiscal sinaliza que retificou ICMS ou PIS/COFINS; o Contábil vê o alerta nas tarefas e na ficha da empresa até dar ciência. |
| **Controle de extratos** | Contas bancárias por empresa; a etapa de importação de extrato só conclui com cada banco marcado. |
| **Conciliação de Despesas** | Motor `despesas_auto`: lê Lançamentos/Balancete/Entradas/Razão do ERP, aplica de-para manual e aprendizado validado, gera a planilha de importação, versiona por competência e concilia com o movimento bancário. |
| **NF de Serviços** | Upload em lote de XML/PDF, extração (ABRASF/nacional, texto, OCR com reparo de CNPJ pelo DV), retenções, sugestão de contas pelo Razão, exportação de lançamentos. |
| **Distribuição de Lucros** | Sócios, provisão e pagamento, IRRF, arquivo de importação contábil e CSV da EFD-Reinf; ligada à etapa da esteira, que só conclui com os arquivos marcados como importados. |
| **Calculadoras** | ICMS-ST por NF (a partir do XML), antecipação, DP (horas extras, férias, 13º, encargos, escala 5x2) — cálculo no navegador, exportação para Excel. |
| **Confronto NF-e** | Cruza notas baixadas × EFD ICMS/IPI (C100), classifica o motivo de cada divergência e gera Excel/Word. |
| **DANFE em lote** | XMLs de NF-e/NFC-e → ZIP ou PDF único, sem gravar nada no servidor. |
| **Chat interno** | Grupos (com foto e painel de participantes), diretas, anexos, reações, edição com histórico, supervisão pelo Admin — tempo real por polling. |
| **Central de POPs** | Procedimentos por setor com versões, busca sem acento, "Ajuda desta tela" e "Como fazer" ligado às etapas. |
| **Continuidade** | Backup agendado com teste de restauro, cofre de senhas com chave fora do banco. |

## Estrutura

```
despesas_auto/        motor de conciliação (sem dependência da web)
sistema_web/          aplicação Flask (app.py, módulos de domínio, templates/, static/)
exemplos/base_demo/   base de conhecimento fictícia da empresa de demonstração
exemplos/analise_demo.py  gera Balancete, Razão e extrato OFX fictícios para a aba Análise
docs/screenshots/     capturas de tela com os dados de demonstração
modelo/               modelo da planilha de despesas (57 colunas)
tests/                testes automatizados
seed_demo.py          popula o banco de demonstração
app.py, processar_cli.py   interfaces Tkinter e linha de comando do motor
```

## Como rodar localmente

Pré-requisito: Python 3.11 ou superior.

```bash
git clone <este repositório>
cd gestao-contabil-publico
python -m venv .venv
.venv\Scripts\activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # opcional: porta, pastas, backup, senha da demonstração
python seed_demo.py               # cria dados_sistema/sistema.db com dados fictícios
python -m sistema_web             # http://localhost:8000
```

No Windows, `Iniciar_Sistema.bat` faz a instalação das dependências, o seed (na primeira vez) e sobe o servidor.

Usuários criados pelo seed (senha `Demo@2026`, ou a definida em `SGCF_DEMO_SENHA`):

| Login | Perfil |
|---|---|
| `admin` | Administrador (vê tudo, inclusive Conciliação de Despesas e log de acessos) |
| `carla`, `fabio` | Coordenadores do Contábil e do Fiscal |
| `caio`, `flavia`, `diego` | Colaboradores do Contábil, Fiscal e DP (veem só a própria carteira) |

O seed também importa na aba **Análise** 12 meses de Balancete, Razão e extrato OFX fictícios de duas empresas; os
arquivos ficam em `exemplos/analise_demo/` para testar a importação pela tela (Análise → Importar). O extrato traz
de propósito uma tarifa não contabilizada, para o painel mostrar um alerta "extrato × Razão".

Para recomeçar do zero: `python seed_demo.py --recriar`.

### Opcional: OCR

A leitura de PDF escaneado usa o Tesseract. No Windows, `Instalar_OCR.bat` instala o programa e o modelo de
português em `ocr/tessdata`. Sem ele, XML e PDF com texto continuam funcionando.

### Motor de conciliação sem a web

```bash
python processar_cli.py --entrada PASTA_COM_RELATORIOS --saida PASTA_DE_SAIDA --cnpj 12345678000195
```

## Telas

Capturas com os dados fictícios do seed (pasta `docs/screenshots/`, temas escuro e claro).

| | |
|---|---|
| ![Análise, tema claro](docs/screenshots/02_analise_claro.png) | ![Gráficos da Análise](docs/screenshots/03_analise_graficos_escuro.png) |
| ![Contas com mais movimento](docs/screenshots/05_analise_contas_escuro.png) | ![Visão geral](docs/screenshots/06_visao_geral_escuro.png) |
| ![Esteira do Contábil com etapas](docs/screenshots/08_tarefa_etapas_escuro.png) | ![Fechamento Fiscal](docs/screenshots/10_fechamento_fiscal_escuro.png) |
| ![Agenda de vencimentos](docs/screenshots/12_agenda_claro.png) | ![Empresas e carteira](docs/screenshots/13_empresas_carteira_escuro.png) |

## Testes

```bash
python -m pytest tests -q
```

Cada teste cria o próprio banco e a própria base em pasta temporária; nenhum depende de rede ou de dados reais.
`tests/test_icmsst_regras.py` e `tests/test_antecipacao_regras.py` executam as regras JavaScript no Windows Script
Host (`cscript`) e são pulados fora do Windows.

## Licença

Todos os direitos reservados (ver [LICENSE](LICENSE)). O código está público apenas para consulta (portfólio); não há licença de uso,
cópia ou redistribuição.

Dependências de terceiros mantêm as próprias licenças — em especial `brazilfiscalreport` (LGPL-3.0), usada sem
modificação como biblioteca na geração de DANFE.
