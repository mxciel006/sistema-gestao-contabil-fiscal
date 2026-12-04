"""Esteira do Contábil por etapas (25/11/2026): modelos por regime, ordem indicativa, permissão só do responsável,
aviso de dependência sem bloqueio, "não se aplica" herdado, revisão opcional e gargalos. Empresas fictícias."""
import pathlib
import sys
from html import unescape
import re

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from sistema_web import db, etapas  # noqa: E402
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401
from test_tarefas_web import preparar, tarefa_de  # noqa: E402

RP, SN = "Fechamento mensal – Real/Presumido", "Fechamento mensal – Simples Nacional"
ALFA, BETA, GAMA, DELTA = "11111111000111", "22222222000122", "33333333000133", "44444444000144"


def instalar_e_gerar(app, admin, comp="2026-10"):
    con = db.conectar(app.config["CAMINHO_DB"])
    con.execute("BEGIN IMMEDIATE")
    r = etapas.instalar_esteira_contabil(con, "teste")
    con.execute("COMMIT")
    con.close()
    tok = csrf(admin, "/configuracoes")
    admin.post("/tarefas/gerar", data={"csrf": tok, "competencia": comp})
    return r


def etapas_de(app, tid):
    return consulta(app, "SELECT * FROM tarefa_etapas WHERE tarefa_id = ? ORDER BY ordem", tid)


def mexer(c, tid, etapa_id, acao, obs=""):
    tok = csrf(c, f"/tarefas/{tid}")
    r = c.post(f"/tarefas/{tid}/etapa", data={"csrf": tok, "etapa_id": etapa_id, "acao": acao, "obs": obs})
    return c.get(r.headers["Location"]).get_data(as_text=True)


def test_piloto_continua_etapa_e_preserva_lista_filtrada(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    fiscal, _, contabil, _ = preparar(app, admin)
    instalar_e_gerar(app, admin)
    tarefa = tarefa_de(app, BETA, RP)
    primeira, segunda, *_ = etapas_de(app, tarefa["id"])
    origem = "/tarefas?ver=depois&ordem=empresa"
    html = contabil.get(origem).get_data(as_text=True)
    link = next(unescape(href) for href in re.findall(r'href="([^"]+#proxima-etapa)"', html)
                if href.startswith(f"/tarefas/{tarefa['id']}?"))
    assert "Continuar próxima etapa" in html and "Ver o que falta liberar" in html
    detalhe = contabil.get(link).get_data(as_text=True)
    assert f'id="proxima-etapa" tabindex="-1">{primeira["nome"]}' in detalhe
    assert 'id="checklist-pendentes"' in detalhe
    assert "<li>Lançamento de NF</li>" in detalhe.split('id="liberacao-fiscal"', 1)[1].split("</section>", 1)[0]
    resposta = contabil.post(f"/tarefas/{tarefa['id']}/etapa",
                             data={"csrf": csrf(contabil, link.split("#")[0]), "etapa_id": primeira["id"],
                                   "acao": "CONCLUIR", "de": origem})
    atualizado = contabil.get(resposta.headers["Location"]).get_data(as_text=True)
    assert f'href="{origem.replace("&", "&amp;")}">← Voltar à lista' in atualizado
    assert f'id="proxima-etapa" tabindex="-1">{segunda["nome"]}' in atualizado
    assert "etapa-CONCLUIDA" in atualizado
    assert fiscal.get(link).status_code == 403


def test_texto_das_etapas():
    assert etapas.ler_texto("1. Importação de extrato\n\n- Regera Fiscal [Fiscal]\nRegera Folha [folha]") == [
        {"nome": "Importação de extrato", "aguarda": None}, {"nome": "Regera Fiscal", "aguarda": "FISCAL"},
        {"nome": "Regera Folha", "aguarda": "DP"}]
    for ruim in ("Etapa [Jurídico]", "A\nA", "x"):
        try:
            etapas.ler_texto(ruim)
        except etapas.ErroEtapa:
            continue
        raise AssertionError(ruim)


def test_esteira_por_regime_ordem_e_anuais_inativas(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    preparar(app, admin)
    r = instalar_e_gerar(app, admin)
    assert len(r["criados"]) == 8 and instalar_e_gerar(app, admin)["existentes"]        # idempotente
    modelos = {m["nome"]: m for m in consulta(app, "SELECT * FROM modelos_obrigacao WHERE departamento = 'CONTABIL'")}
    assert {n for n in ("IBGE", "DEFIS", "VAF", "EBEF", "ECD", "ECF") if modelos[n]["ativo"] == 0} == \
        {"IBGE", "DEFIS", "VAF", "EBEF", "ECD", "ECF"}
    alfa, beta = tarefa_de(app, ALFA, SN), tarefa_de(app, BETA, RP)
    assert tarefa_de(app, GAMA, RP)["responsavel_id"] is None                          # Presumido, sem carteira
    assert not consulta(app, "SELECT 1 FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id "
                             "WHERE t.empresa = ? AND m.nome LIKE 'Fechamento%'", DELTA)  # sem regime: fora
    sn, rp = etapas_de(app, alfa["id"]), etapas_de(app, beta["id"])
    assert len(sn) == 13 and len(rp) == 15
    assert (sn[4]["nome"], sn[8]["nome"]) == ("Regera Folha", "Regera Fiscal")        # Simples: Folha antes
    assert (rp[4]["nome"], rp[7]["nome"]) == ("Regera Fiscal", "Regera Folha")        # Real/Presumido: Fiscal antes
    assert rp[4]["aguarda"] == "FISCAL" and rp[7]["aguarda"] == "DP"
    # editar o modelo não muda a tarefa já gerada
    tok = csrf(admin, "/obrigacoes?departamento=CONTABIL")
    r = admin.post("/obrigacoes/salvar", data={"csrf": tok, "id": modelos[SN]["id"], "departamento": "CONTABIL",
                                               "nome": SN, "regimes": ["SIMPLES"], "periodicidade": "MENSAL",
                                               "meses_apos": "1", "revisao_opcional": "1", "etapas": "Etapa [Jurídico]"})
    assert "Dependência inválida" in admin.get(r.headers["Location"]).get_data(as_text=True)
    admin.post("/obrigacoes/salvar", data={"csrf": tok, "id": modelos[SN]["id"], "departamento": "CONTABIL",
                                           "nome": SN, "regimes": ["SIMPLES"], "periodicidade": "MENSAL",
                                           "meses_apos": "1", "revisao_opcional": "1", "etapas": "Só uma\nDuas [DP]"})
    assert [e["nome"] for e in consulta(app, "SELECT nome FROM modelo_etapas WHERE modelo_id = ? ORDER BY ordem",
                                        modelos[SN]["id"])] == ["Só uma", "Duas"]
    assert len(etapas_de(app, alfa["id"])) == 13
    html = admin.get(f"/obrigacoes?departamento=CONTABIL&editar={modelos[SN]['id']}").get_data(as_text=True)
    assert "Duas [DP]" in html and "revisão opcional" in html


def test_permissao_aviso_nao_se_aplica_revisao_opcional_e_gargalos(ctx):
    app, _ = ctx
    admin = admin_logado(app)
    _carlos, _ana, rob, _ids = preparar(app, admin)
    bia = colaborador_logado(app, admin, "Bia Rocha", "bia", "CONTABIL", nova="SenhaDaBia#1")
    instalar_e_gerar(app, admin)
    beta = tarefa_de(app, BETA, RP)
    ets = etapas_de(app, beta["id"])
    html = rob.get(f"/tarefas/{beta['id']}").get_data(as_text=True)
    assert "Fiscal em andamento" in html and "0 de 15" in html                         # Lançamento de NF em aberto
    # colega do setor não vê nem mexe na empresa que não é dele (tela, painel e rota)
    assert bia.get(f"/tarefas/{beta['id']}").status_code == 403
    tok = csrf(bia, "/tarefas")
    assert bia.post(f"/tarefas/{beta['id']}/etapa", data={"csrf": tok, "etapa_id": ets[0]["id"],
                                                          "acao": "CONCLUIR"}).status_code == 403
    painel = bia.get("/departamento/CONTABIL").get_data(as_text=True)
    assert "Minhas empresas" in painel and "BETA INDUSTRIA" not in painel
    assert "BETA INDUSTRIA" not in bia.get("/tarefas/setor/CONTABIL?competencia=2026-10").get_data(as_text=True)
    assert "BETA INDUSTRIA" in rob.get("/departamento/CONTABIL").get_data(as_text=True)
    assert "BETA INDUSTRIA" in admin.get("/departamento/CONTABIL").get_data(as_text=True)
    # ordem indicativa: o responsável adianta a etapa 5 mesmo com o aviso, e a tarefa entra em andamento
    mexer(rob, beta["id"], ets[4]["id"], "CONCLUIR")
    t = tarefa_de(app, BETA, RP)
    assert t["status"] == "ANDAMENTO" and etapas_de(app, beta["id"])[4]["por"] == "Roberto Dias"
    html = rob.get(f"/tarefas/{beta['id']}").get_data(as_text=True)
    assert "Concluir sem revisão" not in html and "Faltam 14 etapa(s)" in html
    # quadro "Onde as empresas estão paradas" retirado a pedido do usuário (27/11/2026)
    html = rob.get("/tarefas/setor/CONTABIL?competencia=2026-10").get_data(as_text=True)
    assert "Onde as empresas estão paradas" not in html
    estoque = next(e for e in ets if e["nome"] == "Lançamento do estoque")
    mexer(rob, beta["id"], estoque["id"], "NAO_APLICA", "empresa sem estoque")
    for e in etapas_de(app, beta["id"]):
        if e["situacao"] == "PENDENTE":
            mexer(rob, beta["id"], e["id"], "CONCLUIR")
    html = rob.get(f"/tarefas/{beta['id']}").get_data(as_text=True)
    assert "Concluir sem revisão" in html and "Enviar para revisão" in html
    tok = csrf(rob, f"/tarefas/{beta['id']}")
    rob.post(f"/tarefas/{beta['id']}/acao", data={"csrf": tok, "acao": "CONCLUIR"})
    t = tarefa_de(app, BETA, RP)
    assert t["status"] == "CONCLUIDA" and t["revisor_id"] is None
    acoes = [e["acao"] for e in consulta(app, "SELECT acao FROM tarefa_eventos WHERE tarefa_id = ?", beta["id"])]
    assert {"ETAPA_CONCLUIDA", "ETAPA_NAO_APLICA", "CONCLUIU", "INICIOU"} <= set(acoes)
    # concluída: etapas travadas
    assert "Só o responsável" in mexer(rob, beta["id"], ets[0]["id"], "DESFAZER")
    # próxima competência: "não se aplica" já vem marcado e pode ser desfeito
    tok = csrf(admin, "/configuracoes")
    admin.post("/tarefas/gerar", data={"csrf": tok, "competencia": "2026-11"})
    nov = tarefa_de(app, BETA, RP, "2026-11")
    e_nov = next(e for e in etapas_de(app, nov["id"]) if e["nome"] == "Lançamento do estoque")
    assert e_nov["situacao"] == "NAO_SE_APLICA" and e_nov["obs"] == "como na competência anterior"
    mexer(rob, nov["id"], e_nov["id"], "DESFAZER")
    assert etapas_de(app, nov["id"])[e_nov["ordem"] - 1]["situacao"] == "PENDENTE"
