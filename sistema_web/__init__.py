"""Sistema de Gestão Contábil e Fiscal (intranet, ex-Sistema Despesas9) - login individual por departamento, rotinas,
ganchos e auditoria; o motor despesas_auto roda como módulo Conciliação de Despesas do Contábil.

    db       -> SQLite local (parâmetros, log de acessos, empresas) com migrações
    auth     -> senha (Argon2id), bloqueio por tentativas, registro de acessos
    app      -> rotas Flask (login, painel, log de acessos, troca de senha)
    servidor -> sobe o waitress na rede interna (python -m sistema_web)
    senha    -> redefinição da senha pelo console do PC servidor (Redefinir_Senha.bat)
"""
