"""Chat interno (26/11/2026): conversa direta entre setores, anexos, responder, reagir, editar/apagar com original para
o Admin, leitura (entregue/lida), contador, canais (Avisos só Admin escreve), grupos só Admin, supervisão do Admin
(só leitura, não marca lida, vai ao log), busca e polling que não renova a sessão."""
import io
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from test_sistema_web import admin_logado, colaborador_logado, consulta, csrf, ctx  # noqa: E402,F401


def tok(c):
    return csrf(c, "/tarefas")


def test_chat_completo(ctx):
    app, rel = ctx
    admin = admin_logado(app)
    ana = colaborador_logado(app, admin, "Ana Fiscal", "anaf", "FISCAL")
    rui = colaborador_logado(app, admin, "Rui Pessoal", "ruip", "DP")
    bia = colaborador_logado(app, admin, "Bia Contabil", "biac", "CONTABIL")
    ids = {r["login"]: r["id"] for r in consulta(app, "SELECT id, login FROM usuarios")}
    ta, tr, tb, tadm = tok(ana), tok(rui), tok(bia), tok(admin)
    # conversa direta entre setores (Fiscal -> DP); repetir devolve a mesma
    cid = ana.post("/chat/api/direta", data={"csrf": ta, "usuario_id": ids["ruip"]}).get_json()["id"]
    assert ana.post("/chat/api/direta", data={"csrf": ta, "usuario_id": ids["ruip"]}).get_json()["id"] == cid
    assert "erro" in ana.post("/chat/api/direta", data={"csrf": ta, "usuario_id": ids["anaf"]}).get_json()
    # mensagem com print colado + responder
    m1 = ana.post(f"/chat/api/c/{cid}/enviar", data={"csrf": ta, "texto": "Oi Rui, segue a guia",
                  "arquivos": [(io.BytesIO(b"%PDF-1.4 teste"), "guia.pdf"), (io.BytesIO(b"\x89PNG..."), "print.png")]},
                  content_type="multipart/form-data").get_json()["id"]
    d = rui.get("/chat/api/novidades?desde=1").get_json()
    assert d["total"] == 1 and d["por_conversa"][str(cid)] == 1
    r = ana.get(f"/chat/api/c/{cid}").get_json()
    assert r["leitura"]["entregue"] == m1 and r["leitura"]["lida"] == 0          # ✓✓ entregue, ainda não lida
    msgs = rui.get(f"/chat/api/c/{cid}").get_json()["mensagens"]
    assert [a["tipo"] for a in msgs[0]["anexos"]] == ["pdf", "imagem"] and msgs[0]["setor"] == "Fiscal"
    rui.post(f"/chat/api/c/{cid}/lida", data={"csrf": tr, "ate": m1})
    assert ana.get(f"/chat/api/c/{cid}").get_json()["leitura"]["lida"] == m1    # ✓✓ lida
    assert rui.get("/chat/api/novidades").get_json()["total"] == 0
    m2 = rui.post(f"/chat/api/c/{cid}/enviar", data={"csrf": tr, "texto": "Recebido!", "responde_a": m1}).get_json()["id"]
    msgs = ana.get(f"/chat/api/c/{cid}").get_json()["mensagens"]
    assert msgs[1]["resposta"]["id"] == m1 and msgs[1]["resposta"]["autor"] == "Ana Fiscal"
    # reação (alterna)
    ana.post(f"/chat/api/m/{m2}/reagir", data={"csrf": ta, "emoji": "👍"})
    assert rui.get(f"/chat/api/c/{cid}").get_json()["mensagens"][1]["reacoes"]["👍"][0]["nome"] == "Ana Fiscal"
    ana.post(f"/chat/api/m/{m2}/reagir", data={"csrf": ta, "emoji": "👍"})
    assert rui.get(f"/chat/api/c/{cid}").get_json()["mensagens"][1]["reacoes"] == {}
    # editar/apagar: só o autor; colaborador não vê o original, o Admin vê
    assert "erro" in rui.post(f"/chat/api/m/{m1}/editar", data={"csrf": tr, "texto": "x"}).get_json()
    ana.post(f"/chat/api/m/{m1}/editar", data={"csrf": ta, "texto": "Oi Rui, segue a guia do DAS"})
    ana.post(f"/chat/api/m/{m1}/apagar", data={"csrf": ta})
    vista = rui.get(f"/chat/api/c/{cid}").get_json()["mensagens"][0]
    assert vista["apagada"] and vista["texto"] == "" and "original" not in vista and vista["anexos"] == []
    sup = admin.get(f"/chat/api/c/{cid}").get_json()
    assert sup["conversa"]["acesso"] == "SUPERVISAO" and not sup["conversa"]["pode_escrever"]
    orig = sup["mensagens"][0]["original"]
    assert [o["acao"] for o in orig] == ["EDITOU", "APAGOU"] and orig[0]["texto"] == "Oi Rui, segue a guia"
    assert len(sup["mensagens"][0]["anexos"]) == 2                                   # Admin ainda vê os anexos
    assert "erro" in admin.post(f"/chat/api/c/{cid}/enviar", data={"csrf": tadm, "texto": "intromissão"}).get_json()
    assert consulta(app, "SELECT 1 FROM acessos WHERE evento = 'CHAT_SUPERVISAO'")
    assert not consulta(app, "SELECT 1 FROM chat_membros WHERE conversa_id = ? AND usuario_id = ?", cid, ids["admin"])
    # terceiros: sem acesso à conversa nem ao anexo
    assert bia.get(f"/chat/api/c/{cid}").status_code == 403
    aid = consulta(app, "SELECT id FROM chat_anexos ORDER BY id LIMIT 1")[0]["id"]
    assert bia.get(f"/chat/anexo/{aid}").status_code == 404
    assert rui.get(f"/chat/anexo/{aid}").status_code == 404                         # anexo de mensagem apagada
    assert admin.get(f"/chat/anexo/{aid}").status_code == 200
    # canais: Avisos gerais só o Admin escreve; canal do setor
    convs = {c["nome"]: c for c in bia.get("/chat/api/conversas").get_json()["conversas"]}
    assert "Avisos gerais" in convs and "Dep. Contábil" in convs and "Dep. Fiscal" not in convs
    avisos = convs["Avisos gerais"]["id"]
    assert "erro" in bia.post(f"/chat/api/c/{avisos}/enviar", data={"csrf": tb, "texto": "oi"}).get_json()
    assert "id" in admin.post(f"/chat/api/c/{avisos}/enviar", data={"csrf": tadm, "texto": "Reunião às 16h"}).get_json()
    assert bia.get("/chat/api/novidades").get_json()["total"] == 1
    # grupos: só o Admin cria
    assert bia.post("/chat/api/grupo", data={"csrf": tb, "nome": "Fechamento", "membros": [ids["anaf"]]}).status_code == 403
    gid = admin.post("/chat/api/grupo", data={"csrf": tadm, "nome": "Fechamento 11/2026",
                                              "membros": [ids["anaf"], ids["biac"]]}).get_json()["id"]
    assert bia.post(f"/chat/api/c/{gid}/enviar", data={"csrf": tb, "texto": "Bom dia, grupo"}).get_json()["id"]
    assert rui.get(f"/chat/api/c/{gid}").status_code == 403
    assert ana.get(f"/chat/api/c/{gid}").get_json()["leitura"] is None             # leitura só na conversa direta
    # busca: pessoas e mensagens visíveis
    b = ana.get("/chat/api/busca?q=bom dia").get_json()
    assert b["mensagens"] and b["mensagens"][0]["conversa"] == gid
    assert ana.get("/chat/api/busca?q=pessoal").get_json()["pessoas"][0]["nome"] == "Rui Pessoal"
    assert not rui.get("/chat/api/busca?q=bom dia").get_json()["mensagens"]
    # leitura assimétrica: Admin vê a leitura do colaborador; o colaborador nunca vê a do Admin
    cad = bia.post("/chat/api/direta", data={"csrf": tb, "usuario_id": ids["admin"]}).get_json()["id"]
    mb = bia.post(f"/chat/api/c/{cad}/enviar", data={"csrf": tb, "texto": "Admin, pode aprovar?"}).get_json()["id"]
    assert admin.get("/chat/api/novidades").get_json()["por_conversa"][str(cad)] == 1
    admin.post(f"/chat/api/c/{cad}/lida", data={"csrf": tadm, "ate": mb})
    assert str(cad) not in admin.get("/chat/api/novidades").get_json()["por_conversa"]     # contador do Admin limpo
    assert consulta(app, "SELECT lida_id FROM chat_membros WHERE conversa_id = ? AND usuario_id = ?",
                    cad, ids["admin"])[0]["lida_id"] == mb                                 # registro real guardado
    assert bia.get(f"/chat/api/c/{cad}").get_json()["leitura"] == {"entregue": 0, "lida": 0}   # mascarado na API
    ma = admin.post(f"/chat/api/c/{cad}/enviar", data={"csrf": tadm, "texto": "Aprovado"}).get_json()["id"]
    bia.get("/chat/api/novidades")
    bia.post(f"/chat/api/c/{cad}/lida", data={"csrf": tb, "ate": ma})
    assert admin.get(f"/chat/api/c/{cad}").get_json()["leitura"]["lida"] == ma               # Admin vê "Lida"
    assert bia.get(f"/chat/api/c/{cad}").get_json()["leitura"] == {"entregue": 0, "lida": 0}

    # tela do chat e gaveta flutuante nas outras telas (com o aviso de supervisão para o componente)
    html = bia.get("/chat").get_data(as_text=True)
    assert 'data-modo="pagina"' in html and "podem ser acessadas pela administração" in html
    outra = bia.get("/tarefas").get_data(as_text=True)
    assert "chat-fab" not in outra and "chat-gaveta" not in outra and "data-chat-menu" in outra   # sem balão
    # polling não renova a sessão
    rel.avancar(minutes=55)
    assert ana.get("/chat/api/novidades").status_code == 200
    rel.avancar(minutes=10)
    assert ana.get("/chat/api/novidades").status_code == 302

