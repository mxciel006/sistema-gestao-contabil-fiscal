"""Banco SQLite do sistema (disco local do PC servidor, nunca no Z:).

Migrações por PRAGMA user_version: cada item de MIGRACOES é aplicado uma única vez, em ordem.
O log de acessos é somente-inclusão (triggers bloqueiam UPDATE/DELETE; só a coluna 'maquina' pode ser
preenchida depois, porque o nome do computador é resolvido em segundo plano).
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path
from typing import Optional

MIGRACOES = [
    # 1 - Fase 1: parâmetros, log de acessos e empresas (gancho multiempresa)
    """
    CREATE TABLE parametros (
        chave TEXT PRIMARY KEY,
        valor TEXT NOT NULL
    );
    CREATE TABLE acessos (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        data_hora TEXT NOT NULL,
        evento    TEXT NOT NULL,
        nome      TEXT,
        ip        TEXT,
        maquina   TEXT,
        detalhe   TEXT
    );
    CREATE INDEX ix_acessos_data ON acessos(data_hora);
    CREATE INDEX ix_acessos_ip_evento ON acessos(ip, evento, data_hora);
    CREATE TRIGGER acessos_sem_update BEFORE UPDATE OF data_hora, evento, nome, ip, detalhe ON acessos
    BEGIN SELECT RAISE(ABORT, 'log de acessos e somente-inclusao'); END;
    CREATE TRIGGER acessos_sem_delete BEFORE DELETE ON acessos
    BEGIN SELECT RAISE(ABORT, 'log de acessos e somente-inclusao'); END;
    CREATE TABLE empresas (
        cnpj  TEXT PRIMARY KEY,          -- sempre texto, 14 dígitos
        nome  TEXT NOT NULL,
        ativa INTEGER NOT NULL DEFAULT 1
    );
    """,
    # 2 - Fase 2: execuções da automação, arquivos (com SHA-256), versões por competência e trilha de auditoria
    """
    CREATE TABLE execucoes (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        criado_em      TEXT NOT NULL,
        nome           TEXT NOT NULL,     -- quem enviou os arquivos
        ip             TEXT,
        status         TEXT NOT NULL,     -- ANALISADO, FILA, PROCESSANDO, CONCLUIDO, ERRO
        cnpj           TEXT,
        competencias   TEXT,              -- JSON: ["09/2026", ...]
        opcoes         TEXT,              -- JSON das opções do motor
        analise        TEXT,              -- JSON: arquivos reconhecidos, empresas, competências, modo
        avisos         TEXT,              -- JSON: avisos do motor
        mensagem       TEXT,              -- erro amigável
        processado_por TEXT,
        iniciado_em    TEXT,
        concluido_em   TEXT,
        versao_motor   TEXT
    );
    CREATE INDEX ix_execucoes_criado ON execucoes(criado_em);
    CREATE TABLE execucao_arquivos (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        execucao_id INTEGER NOT NULL REFERENCES execucoes(id),
        papel       TEXT NOT NULL,        -- ENTRADA ou SAIDA
        nome        TEXT NOT NULL,
        caminho     TEXT NOT NULL,        -- relativo à pasta da execução
        tamanho     INTEGER NOT NULL,
        sha256      TEXT NOT NULL,
        tipo        TEXT                  -- tipo identificado (entrada) ou competência (saída)
    );
    CREATE INDEX ix_arquivos_execucao ON execucao_arquivos(execucao_id);
    CREATE TABLE execucao_competencias (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        execucao_id     INTEGER NOT NULL REFERENCES execucoes(id),
        cnpj            TEXT NOT NULL,
        competencia     TEXT NOT NULL,    -- MM/AAAA
        versao          INTEGER NOT NULL,
        vigente         INTEGER NOT NULL,
        modo            TEXT NOT NULL,    -- PREENCHIDA ou MONTAGEM
        linhas          INTEGER, importar INTEGER, segregadas INTEGER,
        ok              INTEGER, revisar INTEGER, pendente INTEGER,
        total_origem    TEXT, total_importar TEXT, total_segregado TEXT,   -- texto com 2 casas (sem float no banco)
        batimento_ok    INTEGER,
        UNIQUE (cnpj, competencia, versao)
    );
    CREATE TABLE eventos (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        data_hora   TEXT NOT NULL,
        nome        TEXT,
        ip          TEXT,
        acao        TEXT NOT NULL,
        execucao_id INTEGER,
        detalhe     TEXT
    );
    CREATE INDEX ix_eventos_data ON eventos(data_hora);
    CREATE TRIGGER eventos_sem_update BEFORE UPDATE ON eventos
    BEGIN SELECT RAISE(ABORT, 'trilha de auditoria e somente-inclusao'); END;
    CREATE TRIGGER eventos_sem_delete BEFORE DELETE ON eventos
    BEGIN SELECT RAISE(ABORT, 'trilha de auditoria e somente-inclusao'); END;
    """,
    # 3 - Fase 4: histórico das alterações no De-Para manual (antes/depois de cada inclusão, alteração, exclusão)
    """
    CREATE TABLE depara_alteracoes (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        data_hora   TEXT NOT NULL,
        nome        TEXT,
        ip          TEXT,
        cnpj        TEXT NOT NULL,
        tabela      TEXT NOT NULL,      -- FORNECEDORES ou NATUREZAS
        acao        TEXT NOT NULL,      -- INCLUIR, ALTERAR, EXCLUIR
        antes       TEXT,               -- JSON da linha antes
        depois      TEXT,               -- JSON da linha depois
        sha_antes   TEXT,
        sha_depois  TEXT
    );
    CREATE INDEX ix_depara_data ON depara_alteracoes(data_hora);
    CREATE TRIGGER depara_sem_update BEFORE UPDATE ON depara_alteracoes
    BEGIN SELECT RAISE(ABORT, 'historico do de-para e somente-inclusao'); END;
    CREATE TRIGGER depara_sem_delete BEFORE DELETE ON depara_alteracoes
    BEGIN SELECT RAISE(ABORT, 'historico do de-para e somente-inclusao'); END;
    """,
    # 4 - Monitor de portais do governo (RETIRADO em 17/11/2026; ver _arquivado\monitor_portais_2026-11-17).
    #     A migração fica porque o banco real já está na versão 4; as tabelas ficam sem uso.
    """
    CREATE TABLE portal_verificacoes (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        data_hora TEXT NOT NULL,
        servico   TEXT NOT NULL,
        situacao  TEXT NOT NULL,      -- ONLINE, LENTO, FORA, INDETERMINADO, SEM_INTERNET
        ms        INTEGER,
        http      INTEGER,
        detalhe   TEXT
    );
    CREATE INDEX ix_portal_verif ON portal_verificacoes(servico, data_hora);
    CREATE TABLE portal_reportes (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        data_hora TEXT NOT NULL,
        servico   TEXT NOT NULL,
        nome      TEXT,
        ip        TEXT
    );
    CREATE INDEX ix_portal_rep ON portal_reportes(servico, data_hora);
    """,
    # 5 - Gestão Contábil e Fiscal (23/11/2026): usuários individuais por departamento, rotinas, ganchos.
    #     A senha única anterior vira a senha do usuário 'admin' (mesma senha, mesmo hash).
    """
    CREATE TABLE departamentos (
        codigo TEXT PRIMARY KEY,
        nome   TEXT NOT NULL,     -- exibido como "Dep. <nome>"
        sigla  TEXT NOT NULL,     -- exibido ao lado do usuário: "Carlos (Fiscal)"
        cor    TEXT NOT NULL,
        icone  TEXT NOT NULL,
        ordem  INTEGER NOT NULL
    );
    INSERT INTO departamentos VALUES ('CONTABIL', 'Contábil', 'Contábil', 'verde', 'predio', 1),
                                     ('FISCAL', 'Fiscal', 'Fiscal', 'ciano', 'documento', 2),
                                     ('DP', 'Pessoal (DP)', 'DP', 'violeta', 'pessoa', 3);
    CREATE TABLE usuarios (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        login        TEXT NOT NULL UNIQUE COLLATE NOCASE,
        nome         TEXT NOT NULL,
        perfil       TEXT NOT NULL CHECK (perfil IN ('ADMIN', 'COLABORADOR')),
        departamento TEXT REFERENCES departamentos(codigo),
        senha_hash   TEXT NOT NULL,
        senha_versao INTEGER NOT NULL DEFAULT 1,
        trocar_senha INTEGER NOT NULL DEFAULT 0,   -- 1 = senha temporária: troca obrigatória no próximo acesso
        ativo        INTEGER NOT NULL DEFAULT 1,
        criado_em    TEXT NOT NULL,
        CHECK (perfil = 'ADMIN' OR departamento IS NOT NULL)
    );
    INSERT INTO usuarios (login, nome, perfil, senha_hash, criado_em)
        SELECT 'admin', 'Administrador', 'ADMIN', valor, datetime('now', 'localtime')
        FROM parametros WHERE chave = 'senha_hash';
    DELETE FROM parametros WHERE chave IN ('senha_hash', 'senha_versao');
    CREATE TABLE rotinas (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        departamento   TEXT NOT NULL REFERENCES departamentos(codigo),
        titulo         TEXT NOT NULL,
        icone          TEXT NOT NULL DEFAULT 'tarefa',
        periodicidade  TEXT NOT NULL CHECK (periodicidade IN ('MENSAL', 'SEMANAL', 'AVULSA')),
        dia_prazo      INTEGER,     -- MENSAL: dia do mês (1-31); SEMANAL: 1 = segunda ... 7 = domingo
        data_prazo     TEXT,        -- AVULSA: AAAA-MM-DD
        responsavel_id INTEGER REFERENCES usuarios(id),
        ciclo          TEXT,        -- AAAA-MM (mensal), AAAA-Wss (semanal), UNICO (avulsa)
        status         TEXT NOT NULL DEFAULT 'PENDENTE' CHECK (status IN ('PENDENTE', 'ANDAMENTO', 'CONCLUIDO')),
        progresso      INTEGER NOT NULL DEFAULT 0 CHECK (progresso BETWEEN 0 AND 100),
        atualizado_em  TEXT,
        atualizado_por TEXT,
        ativa          INTEGER NOT NULL DEFAULT 1,
        ordem          INTEGER NOT NULL DEFAULT 0
    );
    -- rotinas padrão por setor: retiradas em 02/12/2026 (migração 25)
    CREATE TABLE rotina_ciclos (        -- situação de cada ciclo encerrado (somente-inclusão)
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        rotina_id    INTEGER NOT NULL REFERENCES rotinas(id),
        ciclo        TEXT NOT NULL,
        status       TEXT NOT NULL,
        progresso    INTEGER NOT NULL,
        responsavel  TEXT,
        encerrado_em TEXT NOT NULL
    );
    CREATE TRIGGER ciclos_sem_update BEFORE UPDATE ON rotina_ciclos
    BEGIN SELECT RAISE(ABORT, 'historico de rotinas e somente-inclusao'); END;
    CREATE TRIGGER ciclos_sem_delete BEFORE DELETE ON rotina_ciclos
    BEGIN SELECT RAISE(ABORT, 'historico de rotinas e somente-inclusao'); END;
    CREATE TABLE ganchos (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        departamento TEXT NOT NULL REFERENCES departamentos(codigo),
        nome         TEXT NOT NULL,
        tipo         TEXT NOT NULL CHECK (tipo IN ('LINK', 'MODULO')),
        destino      TEXT NOT NULL,     -- URL (LINK) ou código do módulo interno (MODULO)
        descricao    TEXT,
        ativo        INTEGER NOT NULL DEFAULT 1,
        criado_em    TEXT NOT NULL,
        criado_por   TEXT
    );
    INSERT INTO ganchos (departamento, nome, tipo, destino, descricao, criado_em, criado_por) VALUES
        ('CONTABIL', 'Conciliação de Despesas', 'MODULO', 'despesas',
         'Monta a planilha Despesas a partir dos relatórios do ERP.', datetime('now', 'localtime'), 'sistema');
    ALTER TABLE acessos ADD COLUMN usuario_id INTEGER;
    ALTER TABLE acessos ADD COLUMN departamento TEXT;
    DROP TRIGGER acessos_sem_update;
    CREATE TRIGGER acessos_sem_update
        BEFORE UPDATE OF data_hora, evento, nome, ip, detalhe, usuario_id, departamento ON acessos
    BEGIN SELECT RAISE(ABORT, 'log de acessos e somente-inclusao'); END;
    """,
    # 6 - (23/11/2026, pedido do usuário) notificações lidas por usuário e senha consultável pelo Admin
    #     (cifrada com chave guardada FORA do banco: dados_sistema/chave_senhas.key; o login continua pelo hash).
    """
    ALTER TABLE usuarios ADD COLUMN senha_cifrada TEXT;
    CREATE TABLE notificacoes_lidas (
        usuario_id INTEGER NOT NULL REFERENCES usuarios(id),
        chave      TEXT NOT NULL,
        lida_em    TEXT NOT NULL,
        PRIMARY KEY (usuario_id, chave)
    );
    """,
    # 7 - v2.1 (23/11/2026): carteira de clientes. Empresas do relatório "Cadastro de empresas" do ERP, com
    #     regime, setores atendidos (módulos do ERP), responsável fixo por setor e modelos de obrigação.
    """
    ALTER TABLE empresas ADD COLUMN codigo INTEGER;            -- código da empresa no ERP
    ALTER TABLE empresas ADD COLUMN apelido TEXT;
    ALTER TABLE empresas ADD COLUMN regime TEXT;               -- SIMPLES, PRESUMIDO, REAL, RET ou NULL (não informado)
    ALTER TABLE empresas ADD COLUMN ie TEXT;
    ALTER TABLE empresas ADD COLUMN cnae TEXT;
    ALTER TABLE empresas ADD COLUMN modulos TEXT;              -- módulos contratados no ERP, como no relatório
    ALTER TABLE empresas ADD COLUMN setor_fiscal INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE empresas ADD COLUMN setor_contabil INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE empresas ADD COLUMN setor_dp INTEGER NOT NULL DEFAULT 1;
    ALTER TABLE empresas ADD COLUMN atualizado_em TEXT;
    ALTER TABLE usuarios ADD COLUMN coordenador INTEGER NOT NULL DEFAULT 0;   -- coordena o próprio departamento
    CREATE TABLE carteira (
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        departamento  TEXT NOT NULL REFERENCES departamentos(codigo),
        usuario_id    INTEGER NOT NULL REFERENCES usuarios(id),
        atualizado_em TEXT NOT NULL,
        atualizado_por TEXT,
        PRIMARY KEY (empresa, departamento)
    );
    CREATE TABLE carteira_historico (           -- somente-inclusão: quem passou a cuidar de qual empresa e quando
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        data_hora    TEXT NOT NULL,
        empresa      TEXT NOT NULL,
        departamento TEXT NOT NULL,
        de_usuario   TEXT,
        para_usuario TEXT,
        por          TEXT
    );
    CREATE INDEX ix_carteira_hist ON carteira_historico(empresa, departamento);
    CREATE TRIGGER carteira_hist_sem_update BEFORE UPDATE ON carteira_historico
    BEGIN SELECT RAISE(ABORT, 'historico da carteira e somente-inclusao'); END;
    CREATE TRIGGER carteira_hist_sem_delete BEFORE DELETE ON carteira_historico
    BEGIN SELECT RAISE(ABORT, 'historico da carteira e somente-inclusao'); END;
    CREATE TABLE modelos_obrigacao (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        departamento   TEXT NOT NULL REFERENCES departamentos(codigo),
        nome           TEXT NOT NULL,
        regimes        TEXT NOT NULL DEFAULT '',   -- códigos separados por vírgula; vazio = todos os regimes
        periodicidade  TEXT NOT NULL CHECK (periodicidade IN ('MENSAL', 'TRIMESTRAL', 'ANUAL')),
        mes_anual      INTEGER,                     -- ANUAL: mês da competência que gera a obrigação (1-12)
        dia_prazo      INTEGER,                     -- dia do prazo (1-31); vazio = sem prazo
        meses_apos     INTEGER NOT NULL DEFAULT 1,  -- prazo no N-ésimo mês após a competência
        dia_nao_util   TEXT NOT NULL DEFAULT 'MANTER' CHECK (dia_nao_util IN ('MANTER', 'ANTECIPAR', 'POSTERGAR')),
        libera_setores INTEGER NOT NULL DEFAULT 0,  -- concluída = libera Contábil/DP da empresa na competência
        aguarda_fiscal INTEGER NOT NULL DEFAULT 0,  -- só começa (sem aviso) depois da liberação do Fiscal
        ativo          INTEGER NOT NULL DEFAULT 1,
        criado_em      TEXT NOT NULL,
        criado_por     TEXT,
        atualizado_em  TEXT,
        atualizado_por TEXT,
        UNIQUE (departamento, nome)
    );
    """,
    # 8 - v2.1 etapa 2 (23/11/2026): tarefas por empresa e competência, com revisão/devolução e histórico.
    """
    CREATE TABLE feriados (
        data      TEXT PRIMARY KEY,                 -- AAAA-MM-DD
        descricao TEXT NOT NULL
    );
    CREATE TABLE tarefas (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa        TEXT NOT NULL REFERENCES empresas(cnpj),
        modelo_id      INTEGER NOT NULL REFERENCES modelos_obrigacao(id),
        departamento   TEXT NOT NULL,
        competencia    TEXT NOT NULL,               -- AAAA-MM
        prazo          TEXT,                        -- AAAA-MM-DD (já ajustado para dia útil quando o modelo pede)
        status         TEXT NOT NULL DEFAULT 'PENDENTE'
                       CHECK (status IN ('PENDENTE', 'ANDAMENTO', 'REVISAO', 'DEVOLVIDA', 'CONCLUIDA')),
        responsavel_id INTEGER REFERENCES usuarios(id),
        revisor_id     INTEGER REFERENCES usuarios(id),
        devolucoes     INTEGER NOT NULL DEFAULT 0,
        concluida_em   TEXT,
        criada_em      TEXT NOT NULL,
        atualizado_em  TEXT,
        atualizado_por TEXT,
        UNIQUE (empresa, modelo_id, competencia)
    );
    CREATE INDEX ix_tarefas_comp ON tarefas(competencia, departamento);
    CREATE INDEX ix_tarefas_resp ON tarefas(responsavel_id, status);
    CREATE TABLE tarefa_eventos (                   -- histórico da tarefa (somente-inclusão)
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        tarefa_id INTEGER NOT NULL REFERENCES tarefas(id),
        data_hora TEXT NOT NULL,
        usuario   TEXT,
        acao      TEXT NOT NULL,
        detalhe   TEXT
    );
    CREATE INDEX ix_tarefa_eventos ON tarefa_eventos(tarefa_id);
    CREATE TRIGGER tarefa_eventos_sem_update BEFORE UPDATE ON tarefa_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da tarefa e somente-inclusao'); END;
    CREATE TRIGGER tarefa_eventos_sem_delete BEFORE DELETE ON tarefa_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da tarefa e somente-inclusao'); END;
    """,
    # 9 - Conciliação de Despesas no banco (24/11/2026, autorizado): lançamentos (Razão/Lançamentos), linhas da Despesas,
    #     movimento bancário, conciliação, regras De-Para de histórico e trava de competência. Carga incremental
    #     por chave única: reenviar não duplica e não apaga baixas já conciliadas.
    """
    CREATE TABLE lancamentos_contabeis (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cnpj TEXT NOT NULL, competencia TEXT NOT NULL, data TEXT NOT NULL, numero TEXT,
        debito INTEGER, credito INTEGER, valor TEXT NOT NULL, historico TEXT,
        historico_padrao TEXT, categoria TEXT, origem TEXT NOT NULL, arquivo_origem TEXT,
        chave TEXT NOT NULL UNIQUE, criado_em TEXT NOT NULL, atualizado_em TEXT
    );
    CREATE INDEX ix_lanc_comp ON lancamentos_contabeis(cnpj, competencia);
    CREATE TABLE despesas_linhas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        execucao_id INTEGER, cnpj TEXT NOT NULL, competencia TEXT NOT NULL, chave TEXT NOT NULL UNIQUE,
        numero TEXT, fornecedor TEXT, cnpj_fornecedor TEXT, natureza TEXT, emissao TEXT, vencimento TEXT,
        valor_parcela TEXT NOT NULL, debito TEXT, credito TEXT, situacao TEXT, destino TEXT, motivo TEXT,
        arquivo_origem TEXT, num_lancamento_erp TEXT,
        movimento_id INTEGER, referencia_baixa TEXT, data_baixa TEXT, valor_pago TEXT, vinculo TEXT,
        criado_em TEXT NOT NULL, atualizado_em TEXT
    );
    CREATE INDEX ix_dlin_comp ON despesas_linhas(cnpj, competencia);
    CREATE TABLE movimento_bancario (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cnpj TEXT NOT NULL, competencia TEXT NOT NULL, data TEXT NOT NULL, titulo TEXT, fornecedor TEXT,
        banco TEXT, historico TEXT, historico_padrao TEXT, categoria TEXT, os TEXT, valor TEXT NOT NULL,
        tipo TEXT NOT NULL CHECK (tipo IN ('PAGAMENTO', 'RECEBIMENTO')),
        situacao TEXT NOT NULL DEFAULT 'SEM_DESPESA'
                 CHECK (situacao IN ('CASADO', 'DIVERGENTE', 'SEM_DESPESA', 'IGNORADO')),
        despesa_linha_id INTEGER, chave TEXT NOT NULL UNIQUE, arquivo_origem TEXT, linha_arquivo INTEGER,
        importado_em TEXT NOT NULL, importado_por TEXT
    );
    CREATE INDEX ix_mov_comp ON movimento_bancario(cnpj, competencia);
    CREATE TABLE regras_historico (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        termo TEXT NOT NULL UNIQUE, categoria TEXT NOT NULL, descricao_padronizada TEXT NOT NULL,
        ativa INTEGER NOT NULL DEFAULT 1, criado_em TEXT NOT NULL, criado_por TEXT
    );
    CREATE TABLE competencias_fechadas (
        cnpj TEXT NOT NULL, competencia TEXT NOT NULL, fechada INTEGER NOT NULL,
        atualizado_em TEXT NOT NULL, atualizado_por TEXT, motivo TEXT,
        PRIMARY KEY (cnpj, competencia)
    );
    CREATE TABLE competencia_eventos (           -- fechar/reabrir (somente-inclusão)
        id INTEGER PRIMARY KEY AUTOINCREMENT, cnpj TEXT NOT NULL, competencia TEXT NOT NULL,
        acao TEXT NOT NULL, data_hora TEXT NOT NULL, usuario TEXT, motivo TEXT
    );
    CREATE TRIGGER comp_eventos_sem_update BEFORE UPDATE ON competencia_eventos
    BEGIN SELECT RAISE(ABORT, 'historico de competencia e somente-inclusao'); END;
    CREATE TRIGGER comp_eventos_sem_delete BEFORE DELETE ON competencia_eventos
    BEGIN SELECT RAISE(ABORT, 'historico de competencia e somente-inclusao'); END;
    INSERT OR IGNORE INTO parametros (chave, valor) VALUES ('conc_dias_uteis', '3'), ('conc_tolerancia', '0.05');
    """,
    # 10 - Esteira do Contábil (25/11/2026, pedido do usuário): etapas ordenadas por modelo (ordem só indicativa),
    #      copiadas para cada tarefa na geração; revisão opcional por modelo; aviso de dependência Fiscal/DP.
    """
    ALTER TABLE modelos_obrigacao ADD COLUMN revisao_opcional INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE modelo_etapas (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        modelo_id  INTEGER NOT NULL REFERENCES modelos_obrigacao(id),
        ordem      INTEGER NOT NULL,
        nome       TEXT NOT NULL,
        aguarda    TEXT CHECK (aguarda IN ('FISCAL', 'DP'))   -- só aviso, nunca bloqueia
    );
    CREATE INDEX ix_modelo_etapas ON modelo_etapas (modelo_id, ordem);
    CREATE TABLE tarefa_etapas (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        tarefa_id  INTEGER NOT NULL REFERENCES tarefas(id),
        ordem      INTEGER NOT NULL,
        nome       TEXT NOT NULL,
        aguarda    TEXT,
        situacao   TEXT NOT NULL DEFAULT 'PENDENTE' CHECK (situacao IN ('PENDENTE', 'CONCLUIDA', 'NAO_SE_APLICA')),
        por        TEXT,
        em         TEXT,
        obs        TEXT,
        UNIQUE (tarefa_id, ordem)
    );
    """,
    # 11 - Rotina visível só para o Admin (25/11/2026, pedido do usuário): a conciliação do Conciliação de Despesas, cujo módulo
    #      também passou a ser exclusivo do Admin.
    """
    ALTER TABLE rotinas ADD COLUMN so_admin INTEGER NOT NULL DEFAULT 0;
    UPDATE rotinas SET so_admin = 1 WHERE titulo LIKE 'Conciliação de Despesas%';
    """,
    # 12 - Presença Online/Offline (25/11/2026): só o "visto por último" fica no banco (o status é em memória,
    #      sistema_web/presenca.py), gravado no máximo a cada 5 min por pessoa.
    """
    ALTER TABLE usuarios ADD COLUMN visto_em TEXT;
    """,
    # 13 - Exclusão de usuários (25/11/2026, decisões do usuário): exclusão LÓGICA (o registro fica para o histórico
    #      continuar ligado ao nome), restaurável por 20 dias; depois o expurgo libera o login e apaga as credenciais.
    """
    ALTER TABLE usuarios ADD COLUMN excluido_em TEXT;
    ALTER TABLE usuarios ADD COLUMN excluido_por TEXT;
    ALTER TABLE usuarios ADD COLUMN expurgado_em TEXT;
    """,
    # 14 - Distribuição de lucros com exportação para o ERP (26/11/2026, sistema_web/lucros.py): sócios por
    #      empresa, contas padrão (sugestão = último uso), plano de contas por empresa (do balancete) e o histórico
    #      das distribuições exportadas (com os arquivos gerados).
    """
    CREATE TABLE socios (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        nome          TEXT NOT NULL,
        documento     TEXT NOT NULL,          -- CPF (11) ou CNPJ (14), só dígitos, sempre texto
        tipo          TEXT NOT NULL CHECK (tipo IN ('PF', 'PJ')),
        participacao  TEXT NOT NULL,          -- percentual com 4 casas, texto (sem float no banco)
        ativo         INTEGER NOT NULL DEFAULT 1,
        conta_lucros_pagar TEXT,              -- último uso (sugestão do mês seguinte)
        conta_banco   TEXT,
        atualizado_em TEXT NOT NULL,
        atualizado_por TEXT,
        UNIQUE (empresa, documento)
    );
    CREATE TABLE lucros_contas (
        empresa                 TEXT PRIMARY KEY REFERENCES empresas(cnpj),
        conta_lucros_acumulados TEXT, conta_lucros_pagar TEXT, conta_banco TEXT, conta_irrf TEXT, historico TEXT,
        atualizado_em TEXT NOT NULL, atualizado_por TEXT
    );
    CREATE TABLE planos_contas (
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        codigo        TEXT NOT NULL,          -- código reduzido do ERP
        classificacao TEXT, descricao TEXT,
        analitica     INTEGER NOT NULL,
        PRIMARY KEY (empresa, codigo)
    );
    CREATE TABLE planos_contas_cargas (
        empresa TEXT PRIMARY KEY REFERENCES empresas(cnpj),
        carregado_em TEXT NOT NULL, por TEXT, arquivo TEXT, contas INTEGER NOT NULL
    );
    CREATE TABLE distribuicoes_lucros (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa        TEXT NOT NULL REFERENCES empresas(cnpj),
        competencia    TEXT NOT NULL,         -- AAAA-MM (mês do lucro; lançamento referente ao mês anterior)
        data_pagamento TEXT NOT NULL,
        total          TEXT NOT NULL,         -- centavos
        dados          TEXT NOT NULL,         -- JSON: sócios, valores, IRRF, contas
        lanctos        BLOB NOT NULL,         -- lanctos.txt gerado (ANSI)
        reinf          BLOB,                  -- CSV "Rendimentos isentos - Excel" (ou nulo)
        criado_em      TEXT NOT NULL,
        criado_por     TEXT
    );
    CREATE INDEX ix_distrib_lucros ON distribuicoes_lucros(empresa, competencia);
    """,
    # 15 - NF de Serviços e Faturas -> ERP (26/11/2026, nf_servicos.py): lotes em rascunho por empresa+competência,
    #      linhas lidas de PDF/XML (arquivos em dados_sistema/nf/<lote>), contas de retenção por empresa e o vínculo
    #      aprendido por CNPJ do fornecedor (só na exportação).
    """
    CREATE TABLE nf_lotes (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        competencia   TEXT NOT NULL,
        situacao      TEXT NOT NULL CHECK (situacao IN ('RASCUNHO', 'EXPORTADO')),
        criado_em     TEXT NOT NULL, criado_por TEXT, atualizado_em TEXT,
        exportado_em  TEXT, exportado_por TEXT,
        lanctos       BLOB
    );
    CREATE INDEX ix_nf_lotes ON nf_lotes(empresa, competencia);
    CREATE TABLE nf_linhas (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        lote_id       INTEGER NOT NULL REFERENCES nf_lotes(id),
        arquivo_nome  TEXT, arquivo_sha TEXT,
        origem        TEXT NOT NULL,          -- XML | PDF | OCR | MANUAL
        proc          TEXT NOT NULL,          -- FILA | PROCESSANDO | PRONTA | ERRO
        erro          TEXT,
        fornecedor    TEXT, documento TEXT, numero TEXT, emissao TEXT, descricao TEXT,
        bruto         INTEGER NOT NULL DEFAULT 0,      -- centavos
        liquido_doc   INTEGER NOT NULL DEFAULT 0,
        iss INTEGER NOT NULL DEFAULT 0, irrf INTEGER NOT NULL DEFAULT 0, inss INTEGER NOT NULL DEFAULT 0,
        pis INTEGER NOT NULL DEFAULT 0, cofins INTEGER NOT NULL DEFAULT 0, csll INTEGER NOT NULL DEFAULT 0,
        conta_debito  TEXT, conta_credito TEXT, sugestao TEXT, complemento TEXT,
        conferir      TEXT,                   -- campos lidos com pouca confiança (some ao salvar a grade)
        texto         TEXT,                   -- texto lido (conferência)
        excluida      INTEGER NOT NULL DEFAULT 0,
        criado_em     TEXT NOT NULL, criado_por TEXT, atualizado_em TEXT, atualizado_por TEXT
    );
    CREATE INDEX ix_nf_linhas ON nf_linhas(lote_id, excluida);
    CREATE INDEX ix_nf_linhas_doc ON nf_linhas(documento, numero);
    CREATE TABLE nf_contas (
        empresa TEXT PRIMARY KEY REFERENCES empresas(cnpj),
        conta_iss TEXT, conta_irrf TEXT, conta_inss TEXT, conta_pis TEXT, conta_cofins TEXT, conta_csll TEXT,
        historico TEXT, atualizado_em TEXT NOT NULL, atualizado_por TEXT
    );
    CREATE TABLE nf_vinculos (
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        documento     TEXT NOT NULL,
        nome          TEXT, conta_debito TEXT, conta_credito TEXT,
        usos          INTEGER NOT NULL DEFAULT 0,
        atualizado_em TEXT NOT NULL, atualizado_por TEXT,
        PRIMARY KEY (empresa, documento)
    );
    """,
    # 16 - Central de Ajuda e POPs (26/11/2026, pops.py): procedimento com cabeçalho, objetivo, pré-requisitos, passos,
    #      pontos de atenção, conferência, links (vídeos/prints só por link), fontes, telas do Sistema e etapas da
    #      esteira ligadas; histórico de versões somente-inclusão. Só o Admin edita.
    """
    CREATE TABLE pops (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        codigo         TEXT NOT NULL UNIQUE,
        titulo         TEXT NOT NULL,
        setor          TEXT NOT NULL CHECK (setor IN ('CONTABIL', 'FISCAL', 'DP', 'GERAL')),
        sistema        TEXT NOT NULL CHECK (sistema IN ('SISTEMA', 'ERP', 'AMBOS', 'OUTRO')),
        periodicidade  TEXT NOT NULL CHECK (periodicidade IN ('DIARIA', 'SEMANAL', 'MENSAL', 'TRIMESTRAL', 'ANUAL',
                                                              'SOB_DEMANDA')),
        objetivo TEXT, prerequisitos TEXT, passos TEXT, atencao TEXT, conferencia TEXT,
        links TEXT,               -- uma por linha: Rótulo | https://...
        fontes TEXT,              -- documentos de origem e páginas oficiais consultadas
        telas TEXT,               -- endpoints do Sistema (atalho "Ajuda desta tela"), separados por vírgula
        etapas TEXT,              -- nomes de etapas da esteira ("Como fazer"), uma por linha
        palavras TEXT,            -- palavras-chave para a busca
        situacao       TEXT NOT NULL DEFAULT 'RASCUNHO' CHECK (situacao IN ('RASCUNHO', 'VIGENTE', 'ARQUIVADO')),
        versao         INTEGER NOT NULL DEFAULT 1,
        revisado_em TEXT, proxima_revisao TEXT,
        criado_em TEXT NOT NULL, criado_por TEXT, atualizado_em TEXT NOT NULL, atualizado_por TEXT
    );
    CREATE TABLE pop_versoes (               -- somente-inclusão: cada gravação guarda a versão completa
        id      INTEGER PRIMARY KEY AUTOINCREMENT,
        pop_id  INTEGER NOT NULL REFERENCES pops(id),
        versao  INTEGER NOT NULL,
        dados   TEXT NOT NULL,
        em      TEXT NOT NULL, por TEXT, motivo TEXT
    );
    CREATE INDEX ix_pop_versoes ON pop_versoes(pop_id, versao);
    CREATE TRIGGER pop_versoes_sem_update BEFORE UPDATE ON pop_versoes
    BEGIN SELECT RAISE(ABORT, 'histórico de versões é somente-inclusão'); END;
    CREATE TRIGGER pop_versoes_sem_delete BEFORE DELETE ON pop_versoes
    BEGIN SELECT RAISE(ABORT, 'histórico de versões é somente-inclusão'); END;
    """,
    # 17 - Chat interno (26/11/2026, chat.py): conversas diretas (1:1), grupos (só o Admin cria) e canais (todos ou
    #      por setor), mensagens com resposta/citação, reações, anexos (arquivos em dados_sistema/chat), leitura e
    #      entrega por membro, e o histórico somente-inclusão de edições/exclusões (o Admin vê o original).
    """
    CREATE TABLE chat_conversas (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        tipo          TEXT NOT NULL CHECK (tipo IN ('DIRETA', 'GRUPO', 'CANAL')),
        nome          TEXT,
        chave         TEXT UNIQUE,            -- DIRETA: '<menor id>-<maior id>'; CANAL: 'canal:<alvo>'
        alvo          TEXT,                   -- CANAL: TODOS ou setor (CONTABIL, FISCAL, DP)
        so_admin_escreve INTEGER NOT NULL DEFAULT 0,
        criado_em     TEXT NOT NULL, criado_por INTEGER REFERENCES usuarios(id),
        ultima_msg_id INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE chat_membros (
        conversa_id   INTEGER NOT NULL REFERENCES chat_conversas(id),
        usuario_id    INTEGER NOT NULL REFERENCES usuarios(id),
        lida_id       INTEGER NOT NULL DEFAULT 0,
        entregue_id   INTEGER NOT NULL DEFAULT 0,
        entrou_em     TEXT NOT NULL,
        PRIMARY KEY (conversa_id, usuario_id)
    );
    CREATE INDEX ix_chat_membros_usuario ON chat_membros(usuario_id);
    CREATE TABLE chat_mensagens (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        conversa_id   INTEGER NOT NULL REFERENCES chat_conversas(id),
        autor_id      INTEGER NOT NULL REFERENCES usuarios(id),
        texto         TEXT NOT NULL DEFAULT '',
        responde_a    INTEGER REFERENCES chat_mensagens(id),
        criado_em     TEXT NOT NULL,
        editado_em    TEXT, apagado_em TEXT
    );
    CREATE INDEX ix_chat_mensagens ON chat_mensagens(conversa_id, id);
    CREATE TABLE chat_versoes (              -- somente-inclusão: texto antes de cada edição/exclusão
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        mensagem_id INTEGER NOT NULL REFERENCES chat_mensagens(id),
        acao        TEXT NOT NULL CHECK (acao IN ('EDITOU', 'APAGOU')),
        texto_antes TEXT NOT NULL,
        em          TEXT NOT NULL
    );
    CREATE TRIGGER chat_versoes_sem_update BEFORE UPDATE ON chat_versoes
    BEGIN SELECT RAISE(ABORT, 'histórico do chat é somente-inclusão'); END;
    CREATE TRIGGER chat_versoes_sem_delete BEFORE DELETE ON chat_versoes
    BEGIN SELECT RAISE(ABORT, 'histórico do chat é somente-inclusão'); END;
    CREATE TABLE chat_anexos (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        mensagem_id INTEGER NOT NULL REFERENCES chat_mensagens(id),
        nome        TEXT NOT NULL, caminho TEXT NOT NULL, tamanho INTEGER NOT NULL, tipo TEXT, sha TEXT
    );
    CREATE INDEX ix_chat_anexos ON chat_anexos(mensagem_id);
    CREATE TABLE chat_reacoes (
        mensagem_id INTEGER NOT NULL REFERENCES chat_mensagens(id),
        usuario_id  INTEGER NOT NULL REFERENCES usuarios(id),
        emoji       TEXT NOT NULL,
        em          TEXT NOT NULL,
        PRIMARY KEY (mensagem_id, usuario_id, emoji)
    );
    """,
    # 18 - NF de Serviços (27/11/2026): bruto preenchido pelo líquido (aviso na grade) e origem da conta débito
    #      sugerida pelo Razão; índice para achar a despesa pela conta do fornecedor no Razão
    """
    ALTER TABLE nf_linhas ADD COLUMN bruto_liquido INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE nf_linhas ADD COLUMN sugestao_debito TEXT;
    CREATE INDEX IF NOT EXISTS ix_lanc_credito ON lancamentos_contabeis(cnpj, credito);
    """,
    # 19 - Obrigações do Fiscal pelo perfil da empresa (27/11/2026): UF/município e características da empresa,
    #      critérios e regra de vencimento do modelo (vigência, local, característica, margem interna, a confirmar),
    #      vencimento legal x prazo interno na tarefa, "não se aplica" na competência, ajuste manual por empresa e
    #      feriados por esfera (nacional, estadual, municipal)
    """
    ALTER TABLE empresas ADD COLUMN uf TEXT;
    ALTER TABLE empresas ADD COLUMN municipio TEXT;
    ALTER TABLE empresas ADD COLUMN caracteristicas TEXT NOT NULL DEFAULT '';
    ALTER TABLE modelos_obrigacao ADD COLUMN tipo_prazo TEXT NOT NULL DEFAULT 'DIA';
    ALTER TABLE modelos_obrigacao ADD COLUMN esfera TEXT NOT NULL DEFAULT 'FEDERAL';
    ALTER TABLE modelos_obrigacao ADD COLUMN locais TEXT NOT NULL DEFAULT '';
    ALTER TABLE modelos_obrigacao ADD COLUMN exceto_locais TEXT NOT NULL DEFAULT '';
    ALTER TABLE modelos_obrigacao ADD COLUMN exige TEXT NOT NULL DEFAULT '';
    ALTER TABLE modelos_obrigacao ADD COLUMN vigencia_inicio TEXT;
    ALTER TABLE modelos_obrigacao ADD COLUMN vigencia_fim TEXT;
    ALTER TABLE modelos_obrigacao ADD COLUMN margem_dias INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE modelos_obrigacao ADD COLUMN condicional INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE modelos_obrigacao ADD COLUMN a_confirmar INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE modelos_obrigacao ADD COLUMN nota TEXT;
    ALTER TABLE tarefas ADD COLUMN vencimento TEXT;
    ALTER TABLE tarefas ADD COLUMN nao_se_aplica INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE feriados_novo (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        data      TEXT NOT NULL,
        descricao TEXT NOT NULL,
        uf        TEXT NOT NULL DEFAULT '',          -- vazio = nacional
        municipio TEXT NOT NULL DEFAULT '',          -- vazio = estadual (com UF) ou nacional
        UNIQUE (data, uf, municipio)
    );
    INSERT INTO feriados_novo (data, descricao) SELECT data, descricao FROM feriados;
    DROP TABLE feriados;
    ALTER TABLE feriados_novo RENAME TO feriados;
    CREATE TABLE empresa_obrigacoes (
        empresa     TEXT NOT NULL REFERENCES empresas(cnpj),
        modelo_id   INTEGER NOT NULL REFERENCES modelos_obrigacao(id),
        modo        TEXT NOT NULL CHECK (modo IN ('SEMPRE', 'NUNCA')),
        dia_proprio INTEGER,
        motivo      TEXT NOT NULL,
        por         TEXT,
        em          TEXT NOT NULL,
        PRIMARY KEY (empresa, modelo_id)
    );
    CREATE TABLE empresa_obrigacoes_hist (       -- somente-inclusão
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa   TEXT NOT NULL,
        modelo_id INTEGER NOT NULL,
        modo      TEXT NOT NULL,                 -- SEMPRE, NUNCA ou PERFIL (voltou a seguir o perfil)
        dia_proprio INTEGER,
        motivo    TEXT,
        por       TEXT,
        em        TEXT NOT NULL
    );
    CREATE TRIGGER emp_obrig_hist_sem_update BEFORE UPDATE ON empresa_obrigacoes_hist
    BEGIN SELECT RAISE(ABORT, 'historico e somente-inclusao'); END;
    CREATE TRIGGER emp_obrig_hist_sem_delete BEFORE DELETE ON empresa_obrigacoes_hist
    BEGIN SELECT RAISE(ABORT, 'historico e somente-inclusao'); END;
    """,
    # 20 - Fechamento por empresa (27/11/2026, pedido do usuário): no Fiscal, 1 tarefa por empresa e competência
    #      ("Fechamento Fiscal") com as obrigações como etapas, cada uma com prazo interno e vencimento legal.
    #      papel do modelo: TAREFA (gera tarefa própria), ETAPA (vira etapa do fechamento do setor) ou FECHAMENTO.
    #      Tarefas substituídas ficam arquivadas (somem das telas; histórico preservado).
    """
    ALTER TABLE modelos_obrigacao ADD COLUMN papel TEXT NOT NULL DEFAULT 'TAREFA';
    ALTER TABLE tarefa_etapas ADD COLUMN modelo_id INTEGER;
    ALTER TABLE tarefa_etapas ADD COLUMN prazo TEXT;
    ALTER TABLE tarefa_etapas ADD COLUMN vencimento TEXT;
    ALTER TABLE tarefas ADD COLUMN arquivada_em TEXT;
    CREATE INDEX ix_tarefa_etapas_modelo ON tarefa_etapas(modelo_id, situacao);
    """,
    # 21 - Foto de perfil (30/11/2026): ICONE ou LOGO (imagens da marca em static/); vazio = iniciais do nome
    """
    ALTER TABLE usuarios ADD COLUMN foto TEXT;
    """,
    # 22 - Comprovantes nas etapas (30/11/2026): opcionais, arquivo guardado 1 mês (depois só o registro)
    """
    CREATE TABLE comprovantes (
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        tarefa_id    INTEGER NOT NULL REFERENCES tarefas(id),
        etapa_id     INTEGER REFERENCES tarefa_etapas(id),   -- vazio = comprovante da tarefa (sem etapas)
        nome         TEXT NOT NULL,
        caminho      TEXT NOT NULL,                          -- relativo a dados_sistema/comprovantes
        tamanho      INTEGER NOT NULL,
        sha          TEXT NOT NULL,
        enviado_por  TEXT,
        enviado_em   TEXT NOT NULL,
        expira_em    TEXT NOT NULL,
        expirado_em  TEXT,
        removido_em  TEXT,
        removido_por TEXT
    );
    CREATE INDEX ix_comprovantes_tarefa ON comprovantes(tarefa_id, etapa_id);
    CREATE INDEX ix_comprovantes_expira ON comprovantes(expira_em);
    """,
    # 23 (01/12/2026): histórico de MVA ajustado da calculadora ICMS-ST por NF (Fiscal), compartilhado pela equipe
    #    (antiga aba _Historico_MVA da CalculadoraMVA.xlsm); só cálculos válidos (MVA ajustada >= original)
    """
    CREATE TABLE historico_mva (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        descricao     TEXT NOT NULL,
        item          TEXT NOT NULL DEFAULT '',
        mva_st        TEXT NOT NULL,                -- percentuais em texto com 4 casas (ex.: '45.0000')
        aliq_inter    TEXT NOT NULL,
        aliq_interna  TEXT NOT NULL,
        mva_ajustada  TEXT NOT NULL,
        criado_em     TEXT NOT NULL,
        criado_por    TEXT NOT NULL,
        usuario_id    INTEGER REFERENCES usuarios(id)
    );
    CREATE INDEX ix_historico_mva_criado ON historico_mva(criado_em);
    """,
    # 24 (02/12/2026): trabalho simultâneo na NF de Serviços. Versão por linha da grade e por conjunto de contas da
    #    empresa: quem salva com uma versão antiga não sobrescreve o que um colega gravou antes (aviso de conflito).
    #    Os gatilhos sobem a versão em QUALQUER alteração (grade, leitura do PDF, completar, exclusão).
    """
    ALTER TABLE nf_linhas ADD COLUMN versao INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE nf_contas ADD COLUMN versao INTEGER NOT NULL DEFAULT 0;
    CREATE TRIGGER tg_nf_linhas_versao AFTER UPDATE ON nf_linhas WHEN NEW.versao = OLD.versao
    BEGIN UPDATE nf_linhas SET versao = OLD.versao + 1 WHERE id = NEW.id; END;
    CREATE TRIGGER tg_nf_contas_versao AFTER UPDATE ON nf_contas WHEN NEW.versao = OLD.versao
    BEGIN UPDATE nf_contas SET versao = OLD.versao + 1 WHERE empresa = NEW.empresa; END;
    CREATE INDEX ix_nf_linhas_fila ON nf_linhas(proc, lote_id);
    """,
    # 25 (02/12/2026, pedido do usuário): ROTINAS INTERNAS retiradas por completo (tarefas avulsas do setor, sem
    #    empresa). Ficam só as rotinas das empresas (tarefas/etapas). Backup antes da exclusão em
    #    dados_sistemaackup_pre_rotinas_*. O registro "Rotina" do log de acessos é mantido (histórico).
    """
    DROP TRIGGER IF EXISTS ciclos_sem_update;
    DROP TRIGGER IF EXISTS ciclos_sem_delete;
    DROP TABLE IF EXISTS rotina_ciclos;
    DROP TABLE IF EXISTS rotinas;
    """,
    # 26 (02/12/2026): índices das consultas por pessoa (carteira de cada um, fila de revisão, log por usuário)
    """
    CREATE INDEX IF NOT EXISTS ix_carteira_usuario ON carteira(usuario_id, departamento);
    CREATE INDEX IF NOT EXISTS ix_tarefas_revisor ON tarefas(revisor_id);
    CREATE INDEX IF NOT EXISTS ix_acessos_usuario ON acessos(usuario_id);
    """,
    # 27 (02/12/2026, pedido do usuário): EMPRESAS DESATIVADAS (clientes encerrados). Reaproveita empresas.ativa
    #    (0 = desativada) e guarda quando, quem e o motivo. Tarefas abertas são arquivadas com o motivo
    #    EMPRESA_DESATIVADA (voltam ao reativar); histórico somente-inclusão de cada desativação/reativação.
    """
    ALTER TABLE empresas ADD COLUMN desativada_em TEXT;
    ALTER TABLE empresas ADD COLUMN desativada_por TEXT;
    ALTER TABLE empresas ADD COLUMN motivo_desativacao TEXT;
    ALTER TABLE tarefas ADD COLUMN arquivada_motivo TEXT;
    CREATE TABLE empresa_situacao_historico (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa   TEXT NOT NULL REFERENCES empresas(cnpj),
        data_hora TEXT NOT NULL,
        acao      TEXT NOT NULL CHECK (acao IN ('DESATIVOU', 'REATIVOU')),
        motivo    TEXT,
        tarefas   INTEGER NOT NULL DEFAULT 0,      -- tarefas arquivadas (DESATIVOU) ou devolvidas (REATIVOU)
        por       TEXT
    );
    CREATE INDEX ix_empresa_situacao ON empresa_situacao_historico(empresa);
    CREATE TRIGGER empresa_situacao_sem_update BEFORE UPDATE ON empresa_situacao_historico
    BEGIN SELECT RAISE(ABORT, 'historico de situacao da empresa e somente-inclusao'); END;
    CREATE TRIGGER empresa_situacao_sem_delete BEFORE DELETE ON empresa_situacao_historico
    BEGIN SELECT RAISE(ABORT, 'historico de situacao da empresa e somente-inclusao'); END;
    """,
    # 28 (03/12/2026, pedido do usuário): PENDÊNCIA "AGUARDANDO FISCAL" aberta pelo Contábil numa etapa da tarefa,
    #    com descrição obrigatória do que o Fiscal precisa fazer. Uma ABERTA por etapa (índice parcial); bloqueia a
    #    etapa até o Fiscal liberar/recusar ou alguém cancelar. Encerrada não muda mais; nada é apagado; eventos
    #    somente-inclusão. O responsável do Fiscal é o ATUAL da carteira (destinatario_id = quem era na abertura).
    """
    CREATE TABLE pendencias_fiscal (
        id               INTEGER PRIMARY KEY AUTOINCREMENT,
        tarefa_id        INTEGER NOT NULL REFERENCES tarefas(id),
        etapa_id         INTEGER NOT NULL REFERENCES tarefa_etapas(id),
        empresa          TEXT NOT NULL REFERENCES empresas(cnpj),
        competencia      TEXT NOT NULL,
        etapa_nome       TEXT NOT NULL,
        descricao        TEXT NOT NULL,
        solicitante_id   INTEGER REFERENCES usuarios(id),
        solicitante      TEXT NOT NULL,
        destinatario_id  INTEGER REFERENCES usuarios(id),
        aberta_em        TEXT NOT NULL,
        situacao         TEXT NOT NULL DEFAULT 'ABERTA'
                         CHECK (situacao IN ('ABERTA', 'LIBERADA', 'RECUSADA', 'CANCELADA')),
        resolvida_em     TEXT,
        resolvida_por_id INTEGER REFERENCES usuarios(id),
        resolvida_por    TEXT,
        resposta         TEXT
    );
    CREATE UNIQUE INDEX ux_pendencia_fiscal_aberta ON pendencias_fiscal(etapa_id) WHERE situacao = 'ABERTA';
    CREATE INDEX ix_pendencias_fiscal_empresa ON pendencias_fiscal(empresa, competencia);
    CREATE INDEX ix_pendencias_fiscal_situacao ON pendencias_fiscal(situacao, resolvida_em);
    CREATE INDEX ix_pendencias_fiscal_tarefa ON pendencias_fiscal(tarefa_id);
    CREATE TRIGGER pendencias_fiscal_sem_delete BEFORE DELETE ON pendencias_fiscal
    BEGIN SELECT RAISE(ABORT, 'pendencia do fiscal nao e apagada'); END;
    CREATE TRIGGER pendencias_fiscal_encerrada BEFORE UPDATE ON pendencias_fiscal WHEN OLD.situacao <> 'ABERTA'
    BEGIN SELECT RAISE(ABORT, 'pendencia do fiscal encerrada nao muda'); END;
    CREATE TRIGGER pendencias_fiscal_fixos BEFORE UPDATE ON pendencias_fiscal
    WHEN NEW.tarefa_id <> OLD.tarefa_id OR NEW.etapa_id <> OLD.etapa_id OR NEW.empresa <> OLD.empresa
      OR NEW.id <> OLD.id OR NEW.solicitante_id IS NOT OLD.solicitante_id
      OR NEW.destinatario_id IS NOT OLD.destinatario_id
      OR NEW.competencia <> OLD.competencia OR NEW.descricao <> OLD.descricao OR NEW.solicitante <> OLD.solicitante
      OR NEW.aberta_em <> OLD.aberta_em OR NEW.etapa_nome <> OLD.etapa_nome
    BEGIN SELECT RAISE(ABORT, 'dados da abertura da pendencia nao mudam'); END;
    CREATE TABLE pendencia_fiscal_eventos (     -- somente-inclusão
        id           INTEGER PRIMARY KEY AUTOINCREMENT,
        pendencia_id INTEGER NOT NULL REFERENCES pendencias_fiscal(id),
        data_hora    TEXT NOT NULL,
        usuario_id   INTEGER REFERENCES usuarios(id),
        usuario      TEXT NOT NULL,
        acao         TEXT NOT NULL CHECK (acao IN ('ABRIU', 'LIBEROU', 'RECUSOU', 'CANCELOU')),
        texto        TEXT
    );
    CREATE INDEX ix_pendencia_fiscal_eventos ON pendencia_fiscal_eventos(pendencia_id);
    CREATE TRIGGER pendencia_fiscal_eventos_sem_update BEFORE UPDATE ON pendencia_fiscal_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da pendencia do fiscal e somente-inclusao'); END;
    CREATE TRIGGER pendencia_fiscal_eventos_sem_delete BEFORE DELETE ON pendencia_fiscal_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da pendencia do fiscal e somente-inclusao'); END;
    """,
    # 29 (03/12/2026, pedido do usuário): CONTROLE POR BANCO na etapa "Importação de extrato". Cadastro das contas
    #    bancárias da empresa (encerrar não apaga; histórico somente-inclusão) e a conferência de cada banco na etapa
    #    marcada [Bancos] (Importado / Sem movimento). Linha só existe para banco já marcado; desfazer apaga a linha
    #    (o registro fica em tarefa_eventos). A marca vale para as etapas PENDENTES das tarefas abertas.
    """
    ALTER TABLE modelo_etapas ADD COLUMN bancos INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE tarefa_etapas ADD COLUMN bancos INTEGER NOT NULL DEFAULT 0;
    UPDATE modelo_etapas SET bancos = 1 WHERE nome = 'Importação de extrato'
      AND modelo_id IN (SELECT id FROM modelos_obrigacao WHERE departamento = 'CONTABIL');
    UPDATE tarefa_etapas SET bancos = 1 WHERE nome = 'Importação de extrato' AND situacao = 'PENDENTE'
      AND tarefa_id IN (SELECT id FROM tarefas WHERE departamento = 'CONTABIL'
                        AND status IN ('PENDENTE', 'ANDAMENTO', 'DEVOLVIDA', 'REVISAO'));
    CREATE TABLE empresa_bancos (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa        TEXT NOT NULL REFERENCES empresas(cnpj),
        nome           TEXT NOT NULL,
        banco          TEXT,
        agencia_conta  TEXT,
        conta_contabil TEXT,
        ativo          INTEGER NOT NULL DEFAULT 1,
        criado_em      TEXT NOT NULL,
        criado_por     TEXT,
        encerrado_em   TEXT,
        encerrado_por  TEXT,
        motivo_encerramento TEXT
    );
    CREATE INDEX ix_empresa_bancos ON empresa_bancos(empresa, ativo);
    CREATE UNIQUE INDEX ux_empresa_bancos_nome ON empresa_bancos(empresa, nome COLLATE NOCASE) WHERE ativo = 1;
    CREATE TRIGGER empresa_bancos_sem_delete BEFORE DELETE ON empresa_bancos
    BEGIN SELECT RAISE(ABORT, 'conta bancaria da empresa nao e apagada: encerre'); END;
    CREATE TABLE empresa_bancos_historico (     -- somente-inclusão
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        banco_id  INTEGER NOT NULL REFERENCES empresa_bancos(id),
        empresa   TEXT NOT NULL,
        data_hora TEXT NOT NULL,
        usuario   TEXT NOT NULL,
        acao      TEXT NOT NULL CHECK (acao IN ('INCLUIU', 'EDITOU', 'ENCERROU', 'REATIVOU')),
        detalhe   TEXT
    );
    CREATE INDEX ix_empresa_bancos_hist ON empresa_bancos_historico(empresa);
    CREATE TRIGGER empresa_bancos_hist_sem_update BEFORE UPDATE ON empresa_bancos_historico
    BEGIN SELECT RAISE(ABORT, 'historico das contas bancarias e somente-inclusao'); END;
    CREATE TRIGGER empresa_bancos_hist_sem_delete BEFORE DELETE ON empresa_bancos_historico
    BEGIN SELECT RAISE(ABORT, 'historico das contas bancarias e somente-inclusao'); END;
    CREATE TABLE tarefa_etapa_bancos (
        id        INTEGER PRIMARY KEY AUTOINCREMENT,
        etapa_id  INTEGER NOT NULL REFERENCES tarefa_etapas(id),
        banco_id  INTEGER NOT NULL REFERENCES empresa_bancos(id),
        nome      TEXT NOT NULL,                -- nome do banco quando foi marcado
        situacao  TEXT NOT NULL CHECK (situacao IN ('IMPORTADO', 'SEM_MOVIMENTO')),
        obs       TEXT,
        por       TEXT NOT NULL,
        em        TEXT NOT NULL,
        UNIQUE (etapa_id, banco_id)
    );
    """,
    # 30 (04/12/2026, pedido do usuário): botão "Aguardando Fiscal" SÓ nas etapas marcadas [Pede Fiscal] no modelo
    #    (modelo_etapas/tarefa_etapas.pede_fiscal). Marcadas: Importa NF de serviços, Regera Fiscal, Provisiona ICMS,
    #    Provisiona Simples Nacional e Provisiona PIS e COFINS, nos modelos do Contábil e nas tarefas do Contábil.
    """
    ALTER TABLE modelo_etapas ADD COLUMN pede_fiscal INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE tarefa_etapas ADD COLUMN pede_fiscal INTEGER NOT NULL DEFAULT 0;
    UPDATE modelo_etapas SET pede_fiscal = 1 WHERE nome IN ('Importa NF de serviços', 'Regera Fiscal', 'Provisiona ICMS',
                   'Provisiona Simples Nacional', 'Provisiona PIS e COFINS')
      AND modelo_id IN (SELECT id FROM modelos_obrigacao WHERE departamento = 'CONTABIL');
    UPDATE tarefa_etapas SET pede_fiscal = 1 WHERE nome IN ('Importa NF de serviços', 'Regera Fiscal', 'Provisiona ICMS',
                   'Provisiona Simples Nacional', 'Provisiona PIS e COFINS')
      AND tarefa_id IN (SELECT id FROM tarefas WHERE departamento = 'CONTABIL');
    """,
    # 31 (04/12/2026, pedido do usuário): (a) ALERTA DE RETIFICAÇÃO do Fiscal (ICMS ou PIS/COFINS), sinalizado na
    #    etapa do Fechamento Fiscal cuja obrigação tem modelos_obrigacao.retificacao; o Contábil dá ciência (não trava
    #    etapa, não expira); histórico somente-inclusão. (b) DISTRIBUIÇÃO DE LUCROS ligada à etapa marcada [Lucros]:
    #    registro de "importado no ERP" (lanctos.txt na Contabilidade, CSV da Reinf no Escrita Fiscal) e descarte
    #    de lote, com histórico somente-inclusão.
    """
    ALTER TABLE modelos_obrigacao ADD COLUMN retificacao TEXT CHECK (retificacao IN ('ICMS', 'PIS_COFINS'));
    UPDATE modelos_obrigacao SET retificacao = 'ICMS' WHERE departamento = 'FISCAL' AND papel = 'ETAPA'
      AND nome IN ('ICMS (MG)', 'ICMS CPR 1200 (SP)', 'EFD ICMS/IPI (MG)', 'EFD ICMS/IPI (SP)');
    UPDATE modelos_obrigacao SET retificacao = 'PIS_COFINS' WHERE departamento = 'FISCAL' AND papel = 'ETAPA'
      AND nome IN ('PIS e Cofins', 'EFD-Contribuições');
    CREATE TABLE retificacoes_fiscal (
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa         TEXT NOT NULL REFERENCES empresas(cnpj),
        competencia     TEXT NOT NULL,                 -- AAAA-MM retificada
        tributo         TEXT NOT NULL CHECK (tributo IN ('ICMS', 'PIS_COFINS')),
        descricao       TEXT NOT NULL,
        valor_anterior  INTEGER,                       -- centavos (opcional)
        valor_novo      INTEGER,                       -- centavos (opcional)
        tarefa_id       INTEGER NOT NULL REFERENCES tarefas(id),
        etapa_id        INTEGER NOT NULL REFERENCES tarefa_etapas(id),
        etapa_nome      TEXT NOT NULL,
        sinalizada_por_id INTEGER NOT NULL REFERENCES usuarios(id),
        sinalizada_por  TEXT NOT NULL,
        sinalizada_em   TEXT NOT NULL,
        situacao        TEXT NOT NULL DEFAULT 'ABERTA' CHECK (situacao IN ('ABERTA', 'CIENTE', 'CANCELADA')),
        encerrada_em    TEXT,
        encerrada_por_id INTEGER REFERENCES usuarios(id),
        encerrada_por   TEXT,
        comentario      TEXT
    );
    CREATE UNIQUE INDEX ux_retificacao_aberta ON retificacoes_fiscal(empresa, competencia, tributo)
      WHERE situacao = 'ABERTA';
    CREATE INDEX ix_retificacoes_empresa ON retificacoes_fiscal(empresa, situacao);
    CREATE INDEX ix_retificacoes_situacao ON retificacoes_fiscal(situacao, encerrada_em);
    CREATE TRIGGER retificacoes_sem_delete BEFORE DELETE ON retificacoes_fiscal
    BEGIN SELECT RAISE(ABORT, 'retificacao nao e apagada: cancele'); END;
    CREATE TRIGGER retificacoes_encerrada BEFORE UPDATE ON retificacoes_fiscal WHEN OLD.situacao <> 'ABERTA'
    BEGIN SELECT RAISE(ABORT, 'retificacao encerrada nao muda'); END;
    CREATE TRIGGER retificacoes_fixos BEFORE UPDATE ON retificacoes_fiscal
    WHEN NEW.empresa IS NOT OLD.empresa OR NEW.competencia IS NOT OLD.competencia OR NEW.tributo IS NOT OLD.tributo
      OR NEW.descricao IS NOT OLD.descricao OR NEW.valor_anterior IS NOT OLD.valor_anterior
      OR NEW.valor_novo IS NOT OLD.valor_novo OR NEW.tarefa_id IS NOT OLD.tarefa_id OR NEW.etapa_id IS NOT OLD.etapa_id
      OR NEW.sinalizada_por_id IS NOT OLD.sinalizada_por_id OR NEW.sinalizada_em IS NOT OLD.sinalizada_em
    BEGIN SELECT RAISE(ABORT, 'dados da retificacao sao fixos'); END;
    CREATE TABLE retificacao_fiscal_eventos (       -- somente-inclusão
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        retificacao_id INTEGER NOT NULL REFERENCES retificacoes_fiscal(id),
        data_hora      TEXT NOT NULL,
        usuario_id     INTEGER,
        usuario        TEXT NOT NULL,
        acao           TEXT NOT NULL CHECK (acao IN ('SINALIZOU', 'CIENTE', 'CANCELOU')),
        texto          TEXT
    );
    CREATE INDEX ix_retificacao_eventos ON retificacao_fiscal_eventos(retificacao_id);
    CREATE TRIGGER retificacao_eventos_sem_update BEFORE UPDATE ON retificacao_fiscal_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da retificacao e somente-inclusao'); END;
    CREATE TRIGGER retificacao_eventos_sem_delete BEFORE DELETE ON retificacao_fiscal_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da retificacao e somente-inclusao'); END;

    ALTER TABLE modelo_etapas ADD COLUMN lucros INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE tarefa_etapas ADD COLUMN lucros INTEGER NOT NULL DEFAULT 0;
    UPDATE modelo_etapas SET lucros = 1 WHERE nome = 'Reinf / Distribuição de Lucros'
      AND modelo_id IN (SELECT id FROM modelos_obrigacao WHERE departamento = 'CONTABIL');
    UPDATE tarefa_etapas SET lucros = 1 WHERE nome = 'Reinf / Distribuição de Lucros'
      AND tarefa_id IN (SELECT id FROM tarefas WHERE departamento = 'CONTABIL');
    ALTER TABLE distribuicoes_lucros ADD COLUMN lanctos_importado_em TEXT;
    ALTER TABLE distribuicoes_lucros ADD COLUMN lanctos_importado_por TEXT;
    ALTER TABLE distribuicoes_lucros ADD COLUMN reinf_importado_em TEXT;
    ALTER TABLE distribuicoes_lucros ADD COLUMN reinf_importado_por TEXT;
    ALTER TABLE distribuicoes_lucros ADD COLUMN descartada_em TEXT;
    ALTER TABLE distribuicoes_lucros ADD COLUMN descartada_por TEXT;
    ALTER TABLE distribuicoes_lucros ADD COLUMN motivo_descarte TEXT;
    CREATE INDEX ix_distribuicoes_lucros_empresa ON distribuicoes_lucros(empresa, competencia);
    CREATE TRIGGER distribuicoes_lucros_sem_delete BEFORE DELETE ON distribuicoes_lucros
    BEGIN SELECT RAISE(ABORT, 'distribuicao de lucros nao e apagada: descarte'); END;
    CREATE TRIGGER distribuicoes_lucros_descartada BEFORE UPDATE ON distribuicoes_lucros
    WHEN OLD.descartada_em IS NOT NULL
    BEGIN SELECT RAISE(ABORT, 'distribuicao descartada nao muda'); END;
    CREATE TABLE distribuicao_lucros_eventos (      -- somente-inclusão
        id              INTEGER PRIMARY KEY AUTOINCREMENT,
        distribuicao_id INTEGER NOT NULL REFERENCES distribuicoes_lucros(id),
        empresa         TEXT NOT NULL,
        data_hora       TEXT NOT NULL,
        usuario         TEXT NOT NULL,
        acao            TEXT NOT NULL CHECK (acao IN ('EXPORTOU', 'LANCTOS_IMPORTADO', 'LANCTOS_DESFEITO',
                                                      'REINF_IMPORTADA', 'REINF_DESFEITA', 'DESCARTOU')),
        detalhe         TEXT
    );
    CREATE INDEX ix_distribuicao_eventos ON distribuicao_lucros_eventos(distribuicao_id);
    CREATE TRIGGER distribuicao_eventos_sem_update BEFORE UPDATE ON distribuicao_lucros_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da distribuicao de lucros e somente-inclusao'); END;
    CREATE TRIGGER distribuicao_eventos_sem_delete BEFORE DELETE ON distribuicao_lucros_eventos
    BEGIN SELECT RAISE(ABORT, 'historico da distribuicao de lucros e somente-inclusao'); END;
    """,
    # 32 (04/12/2026, pedido do usuário): aba ANÁLISE (só Admin), BASE PRÓPRIA (não usa lancamentos_contabeis nem
    #    planos_contas). Importações somente-inclusão (só a marca de desfeita muda, uma vez); reenvio mescla sem
    #    duplicar (chave única); valores em centavos; natureza normalizada por conta (manual prevalece).
    """
    CREATE TABLE analise_importacoes (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        arquivo       TEXT NOT NULL,
        sha256        TEXT NOT NULL,
        tamanho       INTEGER NOT NULL,
        tipo          TEXT NOT NULL,
        periodo_ini   TEXT, periodo_fim TEXT,
        novos         INTEGER NOT NULL DEFAULT 0,
        atualizados   INTEGER NOT NULL DEFAULT 0,
        mantidos      INTEGER NOT NULL DEFAULT 0,
        avisos        TEXT,
        conta_bancaria_id INTEGER,
        por           TEXT NOT NULL,
        em            TEXT NOT NULL,
        desfeita_em   TEXT, desfeita_por TEXT, motivo_desfazer TEXT
    );
    CREATE INDEX ix_analise_imp ON analise_importacoes(empresa, em);
    CREATE TRIGGER analise_imp_sem_delete BEFORE DELETE ON analise_importacoes
    BEGIN SELECT RAISE(ABORT, 'importacoes da analise sao somente-inclusao'); END;
    CREATE TRIGGER analise_imp_dados_fixos BEFORE UPDATE OF empresa, arquivo, sha256, tamanho, tipo, periodo_ini,
        periodo_fim, novos, atualizados, mantidos, avisos, conta_bancaria_id, por, em ON analise_importacoes
    BEGIN SELECT RAISE(ABORT, 'importacoes da analise sao somente-inclusao'); END;
    CREATE TRIGGER analise_imp_desfeita_fixa BEFORE UPDATE ON analise_importacoes WHEN OLD.desfeita_em IS NOT NULL
    BEGIN SELECT RAISE(ABORT, 'importacao ja desfeita'); END;
    CREATE TABLE analise_contas (
        empresa         TEXT NOT NULL REFERENCES empresas(cnpj),
        codigo          INTEGER NOT NULL,
        classificacao   TEXT NOT NULL,
        descricao       TEXT NOT NULL,
        analitica       INTEGER NOT NULL,
        natureza        TEXT NOT NULL,
        natureza_manual TEXT,
        manual_por      TEXT, manual_em TEXT,
        importacao_id   INTEGER REFERENCES analise_importacoes(id),
        PRIMARY KEY (empresa, codigo)
    );
    CREATE INDEX ix_analise_contas_classif ON analise_contas(empresa, classificacao);
    CREATE TABLE analise_saldos (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        periodo_ini   TEXT NOT NULL, periodo_fim TEXT NOT NULL,
        codigo        INTEGER NOT NULL,
        anterior      INTEGER NOT NULL, debito INTEGER NOT NULL, credito INTEGER NOT NULL, atual INTEGER NOT NULL,
        importacao_id INTEGER NOT NULL REFERENCES analise_importacoes(id),
        UNIQUE (empresa, periodo_ini, periodo_fim, codigo)
    );
    CREATE TABLE analise_lancamentos (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa       TEXT NOT NULL REFERENCES empresas(cnpj),
        competencia   TEXT NOT NULL,
        data          TEXT NOT NULL,
        numero        TEXT,
        debito        INTEGER NOT NULL DEFAULT 0,
        credito       INTEGER NOT NULL DEFAULT 0,
        valor         INTEGER NOT NULL,
        historico     TEXT,
        fonte         TEXT NOT NULL,
        importacao_id INTEGER NOT NULL REFERENCES analise_importacoes(id),
        chave         TEXT NOT NULL UNIQUE
    );
    CREATE INDEX ix_analise_lanc_comp ON analise_lancamentos(empresa, competencia);
    CREATE INDEX ix_analise_lanc_data ON analise_lancamentos(empresa, data);
    CREATE INDEX ix_analise_lanc_imp ON analise_lancamentos(importacao_id);
    CREATE TABLE analise_contas_bancarias (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa        TEXT NOT NULL REFERENCES empresas(cnpj),
        apelido        TEXT NOT NULL,
        banco          TEXT, agencia TEXT, conta TEXT,
        conta_contabil INTEGER,
        criado_em      TEXT NOT NULL, criado_por TEXT
    );
    CREATE UNIQUE INDEX ux_analise_cb ON analise_contas_bancarias(empresa, apelido COLLATE NOCASE);
    CREATE TABLE analise_extrato (
        id                INTEGER PRIMARY KEY AUTOINCREMENT,
        empresa           TEXT NOT NULL REFERENCES empresas(cnpj),
        conta_bancaria_id INTEGER NOT NULL REFERENCES analise_contas_bancarias(id),
        competencia       TEXT NOT NULL,
        data              TEXT NOT NULL,
        valor             INTEGER NOT NULL,
        descricao         TEXT, documento TEXT, fitid TEXT,
        fonte             TEXT NOT NULL,
        importacao_id     INTEGER NOT NULL REFERENCES analise_importacoes(id),
        chave             TEXT NOT NULL UNIQUE
    );
    CREATE INDEX ix_analise_ext_comp ON analise_extrato(empresa, competencia);
    CREATE INDEX ix_analise_ext_imp ON analise_extrato(importacao_id);
    CREATE TABLE analise_mapeamentos (
        assinatura    TEXT PRIMARY KEY,
        mapa          TEXT NOT NULL,
        atualizado_em TEXT NOT NULL, por TEXT
    );
    """,
    # 33 - Análise: o que CADA importação trouxe (novo, atualizado ou mantido), para o "Desfazer" não apagar registro
    # que outra importação ativa também trouxe e restaurar o saldo que ela substituiu (revisão de 04/12/2026).
    # tabela: L lançamento, X extrato, S saldo, C conta; chave: a do registro (S = empresa|ini|fim|código,
    # C = empresa|código); anterior: JSON dos valores substituídos (saldo atualizado).
    """
    CREATE TABLE analise_importacao_itens (
        importacao_id INTEGER NOT NULL REFERENCES analise_importacoes(id),
        tabela        TEXT NOT NULL CHECK (tabela IN ('L', 'X', 'S', 'C')),
        chave         TEXT NOT NULL,
        anterior      TEXT,
        PRIMARY KEY (importacao_id, tabela, chave)
    ) WITHOUT ROWID;
    CREATE INDEX ix_analise_itens_chave ON analise_importacao_itens(tabela, chave);
    INSERT OR IGNORE INTO analise_importacao_itens (importacao_id, tabela, chave)
        SELECT importacao_id, 'L', chave FROM analise_lancamentos;
    INSERT OR IGNORE INTO analise_importacao_itens (importacao_id, tabela, chave)
        SELECT importacao_id, 'X', chave FROM analise_extrato;
    INSERT OR IGNORE INTO analise_importacao_itens (importacao_id, tabela, chave)
        SELECT importacao_id, 'S', empresa || '|' || periodo_ini || '|' || periodo_fim || '|' || codigo
        FROM analise_saldos;
    INSERT OR IGNORE INTO analise_importacao_itens (importacao_id, tabela, chave)
        SELECT importacao_id, 'C', empresa || '|' || codigo FROM analise_contas WHERE importacao_id IS NOT NULL;
    """
]


def agora_txt(momento: Optional[dt.datetime] = None) -> str:
    return (momento or dt.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")


def conectar(caminho: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(caminho), timeout=10, isolation_level=None)  # autocommit; transações explícitas
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=10000")
    return con


def inicializar(caminho: Path, pasta_base: Optional[Path] = None) -> None:
    """Cria/atualiza o esquema e cadastra as empresas que já têm base de conhecimento."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    con = conectar(caminho)
    try:
        versao = con.execute("PRAGMA user_version").fetchone()[0]
        for numero, sql in enumerate(MIGRACOES[versao:], start=versao + 1):
            con.executescript(f"BEGIN;\n{sql}\nPRAGMA user_version={numero};\nCOMMIT;")
        if pasta_base and Path(pasta_base).is_dir():
            for d in sorted(Path(pasta_base).iterdir()):
                if d.is_dir() and d.name.isdigit() and len(d.name) == 14:
                    arq = d / "empresa.txt"
                    nome = arq.read_text(encoding="utf-8").strip() if arq.exists() else ""
                    con.execute("INSERT OR IGNORE INTO empresas (cnpj, nome) VALUES (?, ?)", (d.name, nome or d.name))
    finally:
        con.close()


def ler_parametro(con: sqlite3.Connection, chave: str, padrao: Optional[str] = None) -> Optional[str]:
    lin = con.execute("SELECT valor FROM parametros WHERE chave = ?", (chave,)).fetchone()
    return lin["valor"] if lin else padrao


def gravar_parametro(con: sqlite3.Connection, chave: str, valor: str) -> None:
    con.execute("INSERT INTO parametros (chave, valor) VALUES (?, ?) "
                "ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor", (chave, valor))
