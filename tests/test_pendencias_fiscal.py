import sqlite3
from contextlib import closing

import pytest

from sistema_web import db
from test_etapas_web import BETA, RP, etapas_de, instalar_e_gerar, mexer
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx
from test_tarefas_web import preparar, tarefa_de


def test_fluxo_contabil_fiscal(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, _ = preparar(app, admin)
    instalar_e_gerar(app, admin)
    tid = tarefa_de(app, BETA, RP)["id"]
    NF = 3                                     # "Importa NF de serviços" (marca [Pede Fiscal])
    eid = etapas_de(app, tid)[NF]["id"]
    tarefa = f"/tarefas/{tid}"
    quadro = "/pendencias-fiscal"
    descricao = "Conferir os lançamentos fiscais"

    def abrir(texto):
        return rob.post(tarefa + "/aguardar-fiscal", data={
            "csrf": csrf(rob, tarefa), "etapa_id": eid, "descricao": texto})

    def registros():
        return consulta(app, "SELECT * FROM pendencias_fiscal WHERE etapa_id=? ORDER BY id", eid)

    def responder(cliente, acao, texto=""):
        pid = registros()[-1]["id"]
        rota = "cancelar" if acao == "CANCELAR" else "responder"
        return cliente.post(f"{quadro}/{pid}/{rota}", data={
            "csrf": csrf(cliente, quadro), "acao": acao, "texto": texto})

    # botão só nas etapas marcadas [Pede Fiscal]; etapa sem a marca recusa no servidor
    html = rob.get(tarefa).get_data(as_text=True)
    assert html.count("botao-aguarda-fiscal") == 4            # NF de serviços, Regera Fiscal, ICMS, PIS e COFINS
    extrato = etapas_de(app, tid)[0]["id"]
    rob.post(tarefa + "/aguardar-fiscal", data={"csrf": csrf(rob, tarefa), "etapa_id": extrato,
                                                "descricao": descricao})
    assert not consulta(app, "SELECT id FROM pendencias_fiscal WHERE etapa_id=?", extrato)
    abrir("")
    assert not registros()
    abrir(descricao)
    abrir(descricao)
    assert len(registros()) == 1
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        for campo in ("solicitante_id", "destinatario_id"):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(f"UPDATE pendencias_fiscal SET {campo}=NULL WHERE etapa_id=?", (eid,))
    assert descricao in carlos.get("/", follow_redirects=True).get_data(as_text=True)
    assert consulta(app, "SELECT id FROM chat_mensagens WHERE texto LIKE ?", f"%{descricao}%")
    html = rob.get(tarefa).get_data(as_text=True)
    assert descricao in html and ">aguardando Fiscal</span>" in html
    assert descricao in carlos.get(quadro).get_data(as_text=True)
    assert descricao in carlos.get(f"/empresas/{BETA}").get_data(as_text=True)
    for acao in ("CONCLUIR", "NAO_APLICA"):
        mexer(rob, tid, eid, acao)
        assert etapas_de(app, tid)[NF]["situacao"] == "PENDENTE"
    assert responder(ana, "LIBERAR").status_code == 403
    responder(carlos, "RECUSAR")
    assert registros()[0]["situacao"] == "ABERTA"
    responder(carlos, "LIBERAR")
    assert registros()[0]["situacao"] == "LIBERADA"
    assert "Concluído pelo Fiscal" in rob.get(tarefa).get_data(as_text=True)
    assert etapas_de(app, tid)[NF]["situacao"] == "PENDENTE"       # o Contábil ainda conclui
    assert "fiscal liberou" in rob.get("/", follow_redirects=True).get_data(as_text=True).lower()
    abrir(descricao)
    responder(rob, "CANCELAR", "Pedido duplicado")
    assert registros()[-1]["situacao"] == "CANCELADA"
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        con.execute("DELETE FROM carteira WHERE departamento='FISCAL' AND empresa=?", (BETA,))
        for sql in ("UPDATE pendencia_fiscal_eventos SET texto='novo'", "DELETE FROM pendencia_fiscal_eventos"):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(sql)
    abrir(descricao)
    assert descricao in admin.get("/", follow_redirects=True).get_data(as_text=True)
    responder(ana, "RECUSAR", "Corrigir o lançamento")
    assert registros()[-1]["situacao"] == "RECUSADA"
    html = rob.get(tarefa).get_data(as_text=True)
    assert "Recusado pelo Fiscal" in html and "Corrigir o lançamento" in html
    mexer(rob, tid, eid, "CONCLUIR")
    assert etapas_de(app, tid)[NF]["situacao"] != "PENDENTE"
    dp = colaborador_logado(app, admin, "Pessoa DP", "pessoadp", "DP")
    assert dp.get(quadro).status_code == 403


def test_telas_fila_sem_responsavel_e_faixa_no_fiscal(ctx):
    """Posição das telas (abaixo do título), faixa na tarefa do Fiscal com retorno a ela, fila sem responsável
    avisando o coordenador do Fiscal (que responde) e bloqueio do 'não se aplica' da tarefa inteira."""
    app, _ = ctx
    admin = admin_logado(app)
    carlos, ana, rob, ids = preparar(app, admin)
    instalar_e_gerar(app, admin)
    tid = tarefa_de(app, BETA, RP)["id"]
    eid = etapas_de(app, tid)[4]["id"]                 # "Regera Fiscal" (marca [Pede Fiscal])
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        con.execute("UPDATE modelos_obrigacao SET papel = 'FECHAMENTO' WHERE nome = 'Lançamento de NF'")
    fiscal_tid = tarefa_de(app, BETA, "Lançamento de NF")["id"]
    descricao = "Regerar as notas de entrada de outubro"
    rob.post(f"/tarefas/{tid}/aguardar-fiscal", data={"csrf": csrf(rob, f"/tarefas/{tid}"), "etapa_id": eid,
                                                       "descricao": descricao})
    html = rob.get(f"/tarefas/{tid}").get_data(as_text=True)
    assert html.index("<h1>") < html.index(descricao) and "pend-etapa" in html
    for cliente, rota in ((rob, "/tarefas"), (carlos, "/tarefas"), (carlos, "/departamento/FISCAL")):
        pagina = cliente.get(rota, follow_redirects=True).get_data(as_text=True)
        assert 'class="pend-lista"' in pagina, rota          # o sino também cita a pendência, por isso a lista
        assert pagina.index("<h1") < pagina.index('class="pend-lista"'), rota
    ficha = carlos.get(f"/empresas/{BETA}").get_data(as_text=True)
    assert ficha.index("<h1>") < ficha.index('id="pendencias-fiscal"')
    faixa = carlos.get(f"/tarefas/{fiscal_tid}").get_data(as_text=True)
    assert 'id="pendencias-contabil"' in faixa and descricao in faixa
    pid = consulta(app, "SELECT id FROM pendencias_fiscal WHERE etapa_id = ?", eid)[0]["id"]
    r = carlos.post(f"/pendencias-fiscal/{pid}/responder", data={
        "csrf": csrf(carlos, f"/tarefas/{fiscal_tid}"), "acao": "LIBERAR", "texto": "",
        "volta": "fiscal", "tarefa_fiscal": fiscal_tid})
    assert r.headers["Location"].endswith(f"/tarefas/{fiscal_tid}#pendencias-contabil")
    html = rob.get(f"/tarefas/{tid}").get_data(as_text=True)
    assert "Última pendência com o Fiscal: liberada por Carlos Lima" in html

    # sem responsável no Fiscal: coordenador do Fiscal é avisado e responde; a tarefa não vira "não se aplica"
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        con.execute("DELETE FROM carteira WHERE departamento = 'FISCAL' AND empresa = ?", (BETA,))
        con.execute("UPDATE usuarios SET coordenador = 1 WHERE login = 'ana'")
    rob.post(f"/tarefas/{tid}/aguardar-fiscal", data={"csrf": csrf(rob, f"/tarefas/{tid}"), "etapa_id": eid,
                                                       "descricao": descricao + " (fila)"})
    assert "sem responsável" in ana.get("/", follow_redirects=True).get_data(as_text=True)
    with closing(db.conectar(app.config["CAMINHO_DB"])) as con:
        from sistema_web import tarefas
        u = con.execute("SELECT * FROM usuarios WHERE login = 'admin'").fetchone()
        with pytest.raises(tarefas.ErroTarefa):
            con.execute("UPDATE modelos_obrigacao SET condicional = 1 WHERE nome = ?", (RP,))
            tarefas.executar(con, tid, "NAO_APLICA", u, True)
    pid = consulta(app, "SELECT id FROM pendencias_fiscal WHERE situacao = 'ABERTA'")[0]["id"]
    r = ana.post(f"/pendencias-fiscal/{pid}/responder", data={"csrf": csrf(ana, "/pendencias-fiscal"),
                                                              "acao": "LIBERAR", "texto": "ok"})
    assert r.status_code == 302 and "situacao=ENCERRADAS" in r.headers["Location"]
    assert consulta(app, "SELECT situacao FROM pendencias_fiscal WHERE id = ?", pid)[0]["situacao"] == "LIBERADA"
