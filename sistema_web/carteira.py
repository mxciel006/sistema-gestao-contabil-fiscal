"""v2.1 - Carteira de clientes: empresas (relatório "Cadastro de empresas" do ERP), regime tributário, setores
atendidos, responsável fixo por setor e modelos de obrigação dos coordenadores.

Regras confirmadas com o usuário (23/11/2026):
- cada filial é uma empresa própria (ligada à matriz pela raiz do CNPJ);
- regime vem dos relatórios do ERP filtrados por regime (Simples, Presumido, Real, RET); sem relatório = não informado;
  PF Rural incluído em 25/11/2026 a pedido do usuário (produtor rural pessoa física; definido na ficha da empresa);
- setores atendidos vêm dos módulos do ERP: Escrita Fiscal = Fiscal, Contabilidade = Contábil, Folha = DP;
- cada empresa tem UMA pessoa fixa por setor; toda troca fica no histórico (somente-inclusão);
- modelos de obrigação são definidos pelos coordenadores (prazo informado por eles: o sistema não presume prazo legal).
"""
from __future__ import annotations

import datetime as dt
import io
import re
import sqlite3
from typing import Dict, Iterable, List, Optional

from . import auth, db

REGIMES = {"SIMPLES": "Simples Nacional", "PRESUMIDO": "Lucro Presumido", "REAL": "Lucro Real",
           "RET": "RET (Regime Especial de Tributação)", "PF_RURAL": "PF Rural (produtor rural pessoa física)"}
SETORES = {"FISCAL": ("setor_fiscal", "Escrita Fiscal"), "CONTABIL": ("setor_contabil", "Contabilidade"),
           "DP": ("setor_dp", "Folha")}
PERIODICIDADES = {"MENSAL": "Mensal", "TRIMESTRAL": "Trimestral", "ANUAL": "Anual"}
DIA_NAO_UTIL = {"MANTER": "Manter o dia", "ANTECIPAR": "Antecipar para o dia útil anterior",
                "POSTERGAR": "Adiar para o próximo dia útil"}


class ErroCarteira(ValueError):
    pass


def so_digitos(txt) -> str:
    return re.sub(r"\D", "", str(txt or ""))


def doc_real(chave: str) -> str:
    """Chave da empresa -> documento. CNPJ com mais de um cadastro no ERP vira '<cnpj>#<código>'."""
    return str(chave or "").split("#")[0]


def formata_documento(doc: str) -> str:
    sufixo = f" (cód. {doc.split('#')[1]})" if "#" in str(doc) else ""
    return _formata(doc_real(doc)) + sufixo


def _formata(doc: str) -> str:
    d = so_digitos(doc)
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    return d


def eh_filial(doc: str) -> bool:
    d = so_digitos(doc_real(doc))
    return len(d) == 14 and d[8:12] != "0001"


# --------------------------------------------------------------------------------------------- relatório do ERP
def ler_relatorio(conteudo: bytes) -> List[Dict]:
    """Lê o relatório 'CADASTRO DE EMPRESAS' do ERP (.xls/.xlsx). Ignora os cadastros-modelo sem documento
    (EXEMPLO..., BASE RUBRICAS, FOLHA CC...)."""
    from python_calamine import CalamineWorkbook
    try:
        wb = CalamineWorkbook.from_filelike(io.BytesIO(conteudo))
        linhas = wb.get_sheet_by_name(wb.sheet_names[0]).to_python()
    except Exception as exc:  # arquivo que não é planilha
        raise ErroCarteira(f"Não foi possível ler o relatório: {exc}") from None
    cab = None
    for i, r in enumerate(linhas):
        txt = [str(c).strip() for c in r]
        if "Código" in txt and any(t.startswith("CNPJ") for t in txt):
            cab = {nome: txt.index(nome) for nome in txt if nome}
            break
    if cab is None:
        raise ErroCarteira("Não é o relatório 'Cadastro de empresas' do ERP (cabeçalho Código / CNPJ não encontrado).")
    col_doc = next(v for k, v in cab.items() if k.startswith("CNPJ"))
    col = {"codigo": cab["Código"], "apelido": cab.get("Apelido"), "razao": cab.get("Razão social"), "doc": col_doc,
           "ie": cab.get("Insc. estadual"), "cnae": next((v for k, v in cab.items() if k.startswith("CNAE")), None)}
    empresas, atual = [], None
    for r in linhas:
        v0 = r[0] if r else None
        if isinstance(v0, (int, float)) and not isinstance(v0, bool):
            doc = so_digitos(r[col["doc"]])
            atual = None
            if not doc:
                continue
            def cel(k):
                return str(r[col[k]]).strip() if col.get(k) is not None and r[col[k]] not in (None, "") else ""
            atual = {"codigo": int(v0), "apelido": cel("apelido"), "razao": cel("razao") or cel("apelido"),
                     "documento": doc, "ie": cel("ie"), "cnae": cel("cnae"), "modulos": ""}
            empresas.append(atual)
        elif atual is not None and str(v0 or "").strip().startswith("Módulos"):
            atual["modulos"] = next((str(c).strip() for c in r[1:] if c not in (None, "")), "")
    if not empresas:
        raise ErroCarteira("O relatório não tem empresas com CNPJ/CPF.")
    return empresas


def setores_dos_modulos(modulos: str) -> Dict[str, int]:
    return {campo: int(nome_modulo in (modulos or "")) for campo, nome_modulo in SETORES.values()}


def importar_relatorios(con: sqlite3.Connection, geral: Optional[bytes], por_regime: Dict[str, bytes],
                        agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """Atualiza as empresas pelo relatório geral e define o regime pelos relatórios filtrados por regime.
    Não desativa ninguém: empresas que não estão no relatório só são contadas (o Admin decide)."""
    if geral is None and not por_regime:
        raise ErroCarteira("Envie o relatório de empresas e/ou os relatórios por regime.")
    lidos = {"geral": ler_relatorio(geral) if geral else []}
    for reg, conteudo in por_regime.items():
        if reg not in REGIMES:
            raise ErroCarteira("Regime inválido.")
        lidos[reg] = ler_relatorio(conteudo)
    regime_de: Dict[tuple, str] = {}
    for reg in REGIMES:
        for e in lidos.get(reg, []):
            ident = (e["documento"], e["codigo"])
            if ident in regime_de and regime_de[ident] != reg:
                raise ErroCarteira(f"{e['razao']} aparece em dois regimes ({REGIMES[regime_de[ident]]} e "
                                   f"{REGIMES[reg]}). Corrija os relatórios.")
            regime_de[ident] = reg
    cadastros: Dict[tuple, Dict] = {}
    for chave in ["geral"] + list(REGIMES):
        for e in lidos.get(chave, []):
            cadastros.setdefault((e["documento"], e["codigo"]), e)
    codigos_por_doc: Dict[str, set] = {}
    for doc, cod in cadastros:
        codigos_por_doc.setdefault(doc, set()).add(cod)
    todas: Dict[str, Dict] = {}
    for (doc, cod), e in cadastros.items():
        chave = doc
        if len(codigos_por_doc[doc]) > 1:   # mesmo CNPJ com mais de um cadastro (ex.: RET da obra e do imóvel)
            existente = con.execute("SELECT codigo FROM empresas WHERE cnpj = ?", (doc,)).fetchone()
            if not (existente and existente["codigo"] == cod):
                chave = f"{doc}#{cod}"
        todas[chave] = e
    agora_txt = db.agora_txt(agora)
    stats = {"novas": 0, "atualizadas": 0, "com_regime": 0, "fora_do_relatorio": 0, "desativadas_no_relatorio": 0}
    con.execute("BEGIN IMMEDIATE")
    try:
        for doc, e in todas.items():
            atual = con.execute("SELECT * FROM empresas WHERE cnpj = ?", (doc,)).fetchone()
            reg = regime_de.get((e["documento"], e["codigo"]))
            if atual is None:
                s = setores_dos_modulos(e["modulos"])
                con.execute("INSERT INTO empresas (cnpj, nome, ativa, codigo, apelido, regime, ie, cnae, modulos, "
                            "setor_fiscal, setor_contabil, setor_dp, atualizado_em) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (doc, e["razao"], e["codigo"], e["apelido"], reg, e["ie"], e["cnae"], e["modulos"],
                             s["setor_fiscal"], s["setor_contabil"], s["setor_dp"], agora_txt))
                stats["novas"] += 1
            else:
                campos = {"nome": e["razao"] or atual["nome"], "codigo": e["codigo"], "apelido": e["apelido"],
                          "ie": e["ie"], "cnae": e["cnae"], "atualizado_em": agora_txt}
                if e["modulos"] and e["modulos"] != (atual["modulos"] or ""):
                    campos["modulos"] = e["modulos"]          # setores só mudam quando os módulos mudam no ERP
                    campos.update(setores_dos_modulos(e["modulos"]))
                if reg:
                    campos["regime"] = reg
                sets = ", ".join(f"{k} = ?" for k in campos)
                con.execute(f"UPDATE empresas SET {sets} WHERE cnpj = ?", (*campos.values(), doc))
                stats["atualizadas"] += 1
                if not atual["ativa"]:   # a importação nunca reativa (decisão do usuário, 02/12/2026): só avisa
                    stats["desativadas_no_relatorio"] += 1
            if reg:
                stats["com_regime"] += 1
        if geral is not None:
            no_geral = {(e["documento"], e["codigo"]) for e in lidos["geral"]}
            no_relatorio = {k for k, e in todas.items() if (e["documento"], e["codigo"]) in no_geral}
            stats["fora_do_relatorio"] = sum(1 for r in con.execute("SELECT cnpj FROM empresas WHERE ativa = 1")
                                             if r["cnpj"] not in no_relatorio)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    stats["lidas"] = len(todas)
    return stats


# --------------------------------------------------------------------------------------------- empresas e carteira
def empresas(con: sqlite3.Connection, busca: str = "", regime: str = "", setor: str = "", responsavel: str = "",
             situacao: str = "ATIVAS") -> List[Dict]:
    """Empresas com o responsável de cada setor. responsavel: id do usuário, ou SEM:<SETOR> (sem responsável)."""
    resp = {}
    for r in con.execute("SELECT c.*, u.nome FROM carteira c JOIN usuarios u ON u.id = c.usuario_id"):
        resp.setdefault(r["empresa"], {})[r["departamento"]] = {"id": r["usuario_id"], "nome": r["nome"]}
    busca = busca.strip().lower()
    busca_dig = so_digitos(busca)
    saida = []
    for e in con.execute("SELECT * FROM empresas ORDER BY COALESCE(apelido, nome) COLLATE NOCASE"):
        d = dict(e)
        d["responsaveis"] = resp.get(e["cnpj"], {})
        d["filial"] = eh_filial(e["cnpj"])
        if situacao == "ATIVAS" and not e["ativa"]:
            continue
        if situacao in ("DESATIVADAS", "INATIVAS") and e["ativa"]:
            continue
        if busca and not (busca in (e["nome"] or "").lower() or busca in (e["apelido"] or "").lower()
                          or (busca_dig and busca_dig in doc_real(e["cnpj"])) or busca == str(e["codigo"] or "")):
            continue
        if regime == "SEM" and e["regime"]:
            continue
        if regime and regime != "SEM" and e["regime"] != regime:
            continue
        if setor in SETORES and not e[SETORES[setor][0]]:
            continue
        if responsavel.startswith("SEM:"):
            dep = responsavel[4:]
            if dep not in SETORES or not e[SETORES[dep][0]] or dep in d["responsaveis"]:
                continue
        elif responsavel and str(responsavel) not in {str(x["id"]) for x in d["responsaveis"].values()}:
            continue
        saida.append(d)
    return saida


def empresa(con: sqlite3.Connection, cnpj: str) -> Optional[Dict]:
    lista = [e for e in empresas(con, situacao="TODAS") if e["cnpj"] == cnpj]
    return lista[0] if lista else None


def pode_atuar(con: sqlite3.Connection, usuario_id: int, departamento: str) -> Optional[sqlite3.Row]:
    """Responsável válido para o setor: colaborador ativo do setor ou Admin ativo."""
    u = con.execute("SELECT * FROM usuarios WHERE id = ? AND ativo = 1", (usuario_id,)).fetchone()
    if u is None or (u["perfil"] != auth.ADMIN and u["departamento"] != departamento):
        return None
    return u


def definir_responsavel(con: sqlite3.Connection, cnpjs: Iterable[str], departamento: str,
                        usuario_id: Optional[int], quem: str, agora: Optional[dt.datetime] = None) -> int:
    """Atribui (ou remove, usuario_id=None) o responsável do setor para várias empresas. Devolve quantas mudaram."""
    if departamento not in SETORES:
        raise ErroCarteira("Setor inválido.")
    novo = None
    if usuario_id is not None:
        novo = pode_atuar(con, usuario_id, departamento)
        if novo is None:
            raise ErroCarteira("O responsável precisa ser um usuário ativo do setor (ou Admin).")
    agora_txt = db.agora_txt(agora)
    mudou = 0
    con.execute("BEGIN IMMEDIATE")
    try:
        for cnpj in cnpjs:
            e = con.execute("SELECT * FROM empresas WHERE cnpj = ?", (cnpj,)).fetchone()
            if e is None or not e["ativa"]:
                continue   # desativada: carteira mantida como estava (decisão de 02/12/2026)
            if novo is not None and not e[SETORES[departamento][0]]:
                continue   # empresa não é atendida por este setor
            atual = con.execute("SELECT c.usuario_id, u.nome FROM carteira c JOIN usuarios u ON u.id = c.usuario_id "
                                "WHERE c.empresa = ? AND c.departamento = ?", (cnpj, departamento)).fetchone()
            if (atual["usuario_id"] if atual else None) == usuario_id:
                continue
            if usuario_id is None:
                con.execute("DELETE FROM carteira WHERE empresa = ? AND departamento = ?", (cnpj, departamento))
            else:
                con.execute("INSERT INTO carteira (empresa, departamento, usuario_id, atualizado_em, atualizado_por) "
                            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(empresa, departamento) DO UPDATE SET "
                            "usuario_id = excluded.usuario_id, atualizado_em = excluded.atualizado_em, "
                            "atualizado_por = excluded.atualizado_por", (cnpj, departamento, usuario_id, agora_txt, quem))
            con.execute("INSERT INTO carteira_historico (data_hora, empresa, departamento, de_usuario, para_usuario, por) "
                        "VALUES (?, ?, ?, ?, ?, ?)", (agora_txt, cnpj, departamento, atual["nome"] if atual else None,
                                                      novo["nome"] if novo else None, quem))
            from . import tarefas  # import tardio: tarefas usa este módulo
            tarefas.seguir_carteira(con, cnpj, departamento, usuario_id, quem, agora)
            mudou += 1
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return mudou


def transferir_carteira(con: sqlite3.Connection, departamento: str, de_id: int, para_id: int, quem: str,
                        agora: Optional[dt.datetime] = None) -> int:
    """Passa todas as empresas de uma pessoa para outra no setor (ex.: férias, desligamento)."""
    if de_id == para_id:
        raise ErroCarteira("Escolha pessoas diferentes.")
    cnpjs = [r["empresa"] for r in con.execute("SELECT empresa FROM carteira WHERE departamento = ? AND usuario_id = ?",
                                               (departamento, de_id))]
    if not cnpjs:
        raise ErroCarteira("Essa pessoa não tem empresas neste setor.")
    return definir_responsavel(con, cnpjs, departamento, para_id, quem, agora)


def atualizar_ficha(con: sqlite3.Connection, cnpj: str, regime: str, setores: Dict[str, bool],
                    agora: Optional[dt.datetime] = None) -> None:
    """Regime e setores atendidos. A situação (ativa/desativada) muda só por desativar()/reativar()."""
    if regime and regime not in REGIMES:
        raise ErroCarteira("Regime inválido.")
    con.execute("UPDATE empresas SET regime = ?, setor_fiscal = ?, setor_contabil = ?, setor_dp = ?, "
                "atualizado_em = ? WHERE cnpj = ?",
                (regime or None, int(setores.get("FISCAL", False)), int(setores.get("CONTABIL", False)),
                 int(setores.get("DP", False)), db.agora_txt(agora), cnpj))
    for dep, (campo, _m) in SETORES.items():   # setor deixou de atender: sai da carteira (fica no histórico)
        if not setores.get(dep, False):
            con.execute("DELETE FROM carteira WHERE empresa = ? AND departamento = ?", (cnpj, dep))


# ------------------------------------------------------------------- empresas desativadas (02/12/2026, migração 27)
# Decisões do usuário: só o Admin desativa/reativa; inativação lógica (nada é apagado); tarefas abertas ARQUIVADAS
# (arquivada_motivo = EMPRESA_DESATIVADA) e devolvidas ao reativar; carteira MANTIDA (não conta na carteira ativa);
# histórico consultável só por Admin e coordenadores; a importação do ERP nunca reativa.
MOTIVO_ARQUIVO = "EMPRESA_DESATIVADA"
MOTIVO_MAX = 300


def desativar(con: sqlite3.Connection, cnpj: str, motivo: str, quem: str,
              agora: Optional[dt.datetime] = None) -> int:
    """Marca a empresa como desativada e arquiva as tarefas abertas. Devolve quantas tarefas foram arquivadas."""
    from . import tarefas  # import tardio: tarefas usa este módulo
    motivo = " ".join((motivo or "").split())[:MOTIVO_MAX]
    agora_txt = db.agora_txt(agora)
    con.execute("BEGIN IMMEDIATE")
    try:
        e = con.execute("SELECT * FROM empresas WHERE cnpj = ?", (cnpj,)).fetchone()
        if e is None:
            raise ErroCarteira("Empresa não encontrada.")
        if not e["ativa"]:
            raise ErroCarteira("A empresa já está desativada.")
        con.execute("UPDATE empresas SET ativa = 0, desativada_em = ?, desativada_por = ?, motivo_desativacao = ? "
                    "WHERE cnpj = ?", (agora_txt, quem, motivo or None, cnpj))
        marc = ",".join("?" * len(tarefas.ABERTAS))
        ids = [r["id"] for r in con.execute(f"SELECT id FROM tarefas WHERE empresa = ? AND arquivada_em IS NULL "
                                            f"AND status IN ({marc})", (cnpj, *tarefas.ABERTAS))]
        for tid in ids:
            con.execute("UPDATE tarefas SET arquivada_em = ?, arquivada_motivo = ? WHERE id = ?",
                        (agora_txt, MOTIVO_ARQUIVO, tid))
            con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                        (tid, agora_txt, quem, "ARQUIVADA", "empresa desativada" + (f": {motivo}" if motivo else "")))
        con.execute("INSERT INTO empresa_situacao_historico (empresa, data_hora, acao, motivo, tarefas, por) "
                    "VALUES (?, ?, 'DESATIVOU', ?, ?, ?)", (cnpj, agora_txt, motivo or None, len(ids), quem))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(ids)


def reativar(con: sqlite3.Connection, cnpj: str, quem: str, agora: Optional[dt.datetime] = None) -> int:
    """Volta a empresa a ativa e desarquiva SÓ as tarefas arquivadas pela desativação. Devolve quantas voltaram.
    A carteira foi mantida, então cada tarefa volta com o responsável atual da carteira do setor."""
    agora_txt = db.agora_txt(agora)
    con.execute("BEGIN IMMEDIATE")
    try:
        e = con.execute("SELECT * FROM empresas WHERE cnpj = ?", (cnpj,)).fetchone()
        if e is None:
            raise ErroCarteira("Empresa não encontrada.")
        if e["ativa"]:
            raise ErroCarteira("A empresa já está ativa.")
        con.execute("UPDATE empresas SET ativa = 1, desativada_em = NULL, desativada_por = NULL, "
                    "motivo_desativacao = NULL WHERE cnpj = ?", (cnpj,))
        ids = [r["id"] for r in con.execute("SELECT id FROM tarefas WHERE empresa = ? AND arquivada_motivo = ? "
                                            "AND arquivada_em IS NOT NULL", (cnpj, MOTIVO_ARQUIVO))]
        for tid in ids:
            con.execute("UPDATE tarefas SET arquivada_em = NULL, arquivada_motivo = NULL WHERE id = ?", (tid,))
            con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, ?, ?)",
                        (tid, agora_txt, quem, "DESARQUIVADA", "empresa reativada"))
        con.execute("INSERT INTO empresa_situacao_historico (empresa, data_hora, acao, motivo, tarefas, por) "
                    "VALUES (?, ?, 'REATIVOU', NULL, ?, ?)", (cnpj, agora_txt, len(ids), quem))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(ids)


def historico_situacao(con: sqlite3.Connection, cnpj: str) -> list:
    return con.execute("SELECT * FROM empresa_situacao_historico WHERE empresa = ? ORDER BY id DESC",
                       (cnpj,)).fetchall()


def contagem_situacao(con: sqlite3.Connection) -> Dict[str, int]:
    r = con.execute("SELECT SUM(ativa = 1) a, SUM(ativa = 0) d FROM empresas").fetchone()
    return {"ATIVAS": r["a"] or 0, "DESATIVADAS": r["d"] or 0}


def historico_carteira(con: sqlite3.Connection, cnpj: str) -> list:
    return con.execute("SELECT * FROM carteira_historico WHERE empresa = ? ORDER BY id DESC LIMIT 50",
                       (cnpj,)).fetchall()


def resumo_carteira(con: sqlite3.Connection) -> List[Dict]:
    """Por setor: empresas atendidas, com e sem responsável, e quantas por pessoa."""
    saida = []
    for dep, (campo, _m) in SETORES.items():
        total = con.execute(f"SELECT COUNT(*) n FROM empresas WHERE ativa = 1 AND {campo} = 1").fetchone()["n"]
        por_pessoa = con.execute(
            f"SELECT u.id, u.nome, COUNT(*) n FROM carteira c JOIN usuarios u ON u.id = c.usuario_id "
            f"JOIN empresas e ON e.cnpj = c.empresa WHERE c.departamento = ? AND e.ativa = 1 AND e.{campo} = 1 "
            f"GROUP BY u.id ORDER BY n DESC", (dep,)).fetchall()
        com = sum(r["n"] for r in por_pessoa)
        saida.append({"departamento": dep, "total": total, "com": com, "sem": total - com, "por_pessoa": por_pessoa})
    return saida


# --------------------------------------------------------------------------------------------- modelos de obrigação
CAMPOS_MODELO = ("departamento", "nome", "regimes", "periodicidade", "mes_anual", "dia_prazo", "meses_apos",
                 "dia_nao_util", "libera_setores", "aguarda_fiscal")


def modelos(con: sqlite3.Connection, departamento: Optional[str] = None, so_ativos: bool = False) -> list:
    sql = "SELECT * FROM modelos_obrigacao WHERE 1 = 1"
    args: list = []
    if departamento:
        sql += " AND departamento = ?"
        args.append(departamento)
    if so_ativos:
        sql += " AND ativo = 1"
    return con.execute(sql + " ORDER BY departamento, nome COLLATE NOCASE", args).fetchall()


def _inteiro(valor, minimo, maximo, rotulo, obrigatorio=False) -> Optional[int]:
    if valor in (None, ""):
        if obrigatorio:
            raise ErroCarteira(f"Informe {rotulo}.")
        return None
    try:
        n = int(float(str(valor).replace(",", ".")))
    except ValueError:
        raise ErroCarteira(f"{rotulo}: número inválido.") from None
    if not minimo <= n <= maximo:
        raise ErroCarteira(f"{rotulo}: use de {minimo} a {maximo}.")
    return n


def validar_modelo(campos: Dict) -> Dict:
    dep = campos.get("departamento", "")
    if dep not in SETORES:
        raise ErroCarteira("Setor inválido.")
    nome = " ".join(str(campos.get("nome") or "").split())
    if not 2 <= len(nome) <= 80:
        raise ErroCarteira("Informe o nome da obrigação (2 a 80 caracteres).")
    regs = campos.get("regimes") or []
    if isinstance(regs, str):
        regs = [r.strip().upper() for r in re.split(r"[,;/]", regs) if r.strip()]
    regs = [r for r in regs if r != "TODOS"]
    if any(r not in REGIMES for r in regs):
        raise ErroCarteira(f"Regime inválido em {nome}: use {', '.join(REGIMES)} ou TODOS.")
    per = str(campos.get("periodicidade") or "").upper()
    if per not in PERIODICIDADES:
        raise ErroCarteira(f"Periodicidade inválida em {nome}.")
    nao_util = str(campos.get("dia_nao_util") or "MANTER").upper()
    if nao_util not in DIA_NAO_UTIL:
        raise ErroCarteira(f"Regra de dia não útil inválida em {nome}.")
    return {"departamento": dep, "nome": nome, "regimes": ",".join(r for r in REGIMES if r in regs),
            "periodicidade": per,
            "mes_anual": _inteiro(campos.get("mes_anual"), 1, 12, "Mês da competência (anual)", per == "ANUAL")
            if per == "ANUAL" else None,
            "dia_prazo": _inteiro(campos.get("dia_prazo"), 1, 31, "Dia do prazo"),
            "meses_apos": _inteiro(campos.get("meses_apos") if campos.get("meses_apos") not in (None, "") else 1,
                                   0, 12, "Meses após a competência"),
            "dia_nao_util": nao_util, "libera_setores": int(bool(campos.get("libera_setores"))),
            "aguarda_fiscal": int(bool(campos.get("aguarda_fiscal")) and dep != "FISCAL"),
            # a planilha não traz esta coluna: sem a chave, o valor atual do modelo é mantido
            **({"revisao_opcional": int(bool(campos["revisao_opcional"]))} if "revisao_opcional" in campos else {}),
            **({"retificacao": _retificacao(campos["retificacao"], dep, nome)} if "retificacao" in campos else {}),
            **_criterios(campos, nome, per)}


def _retificacao(valor, dep: str, nome: str) -> Optional[str]:
    """Alerta de retificação (04/12/2026): só obrigações do Fiscal; ICMS ou PIS/COFINS (vazio = sem botão)."""
    valor = str(valor or "").strip().upper()
    if not valor or dep != "FISCAL":
        return None
    if valor not in ("ICMS", "PIS_COFINS"):
        raise ErroCarteira(f"Tributo da retificação inválido em {nome}: use ICMS ou PIS/COFINS.")
    return valor


def _comp_opcional(valor, rotulo: str) -> Optional[str]:
    valor = str(valor or "").strip()
    if not valor:
        return None
    m = re.fullmatch(r"(\d{4})-(\d{2})", valor) or re.fullmatch(r"(\d{2})/(\d{4})", valor)
    if not m:
        raise ErroCarteira(f"{rotulo}: use AAAA-MM.")
    ano, mes = (m.group(1), m.group(2)) if len(m.group(1)) == 4 else (m.group(2), m.group(1))
    if not 1 <= int(mes) <= 12:
        raise ErroCarteira(f"{rotulo}: mês inválido.")
    return f"{ano}-{mes}"


def _criterios(campos: Dict, nome: str, per: str) -> Dict:
    """Perfil/vencimento (27/11/2026). Só entram as chaves enviadas (a planilha antiga não as traz)."""
    from . import perfil_fiscal as pf
    d: Dict = {}
    if "papel" in campos:
        papel = str(campos.get("papel") or "TAREFA").upper()
        if papel not in pf.PAPEIS:
            raise ErroCarteira(f"Uso inválido em {nome}.")
        d["papel"] = papel
    if "tipo_prazo" in campos:
        tipo = str(campos.get("tipo_prazo") or "DIA").upper()
        if tipo not in pf.TIPOS_PRAZO:
            raise ErroCarteira(f"Tipo de vencimento inválido em {nome}.")
        d["tipo_prazo"] = tipo
        if tipo == "DIA_UTIL" and not campos.get("dia_prazo"):
            raise ErroCarteira(f"{nome}: informe qual dia útil (ex.: 5 para o 5º dia útil).")
    if "esfera" in campos:
        esf = str(campos.get("esfera") or "FEDERAL").upper()
        if esf not in pf.ESFERAS:
            raise ErroCarteira(f"Esfera inválida em {nome}.")
        d["esfera"] = esf
    for k in ("locais", "exceto_locais"):
        if k in campos:
            try:
                d[k] = ",".join(pf.ler_locais(campos.get(k)))
            except pf.ErroPerfil as exc:
                raise ErroCarteira(str(exc)) from None
    if "exige" in campos:
        ex = str(campos.get("exige") or "").upper()
        if ex and ex not in pf.CARACTERISTICAS:
            raise ErroCarteira(f"Característica inválida em {nome}.")
        d["exige"] = ex
    if "vigencia_inicio" in campos:
        d["vigencia_inicio"] = _comp_opcional(campos.get("vigencia_inicio"), "Vale a partir de")
    if "vigencia_fim" in campos:
        d["vigencia_fim"] = _comp_opcional(campos.get("vigencia_fim"), "Vale até")
    if d.get("vigencia_inicio") and d.get("vigencia_fim") and d["vigencia_fim"] < d["vigencia_inicio"]:
        raise ErroCarteira(f"{nome}: a vigência termina antes de começar.")
    if "margem_dias" in campos:
        d["margem_dias"] = _inteiro(campos.get("margem_dias") or 0, 0, 15, "Margem do prazo interno") or 0
    for k in ("condicional", "a_confirmar"):
        if k in campos:
            d[k] = int(bool(campos[k]))
    if "nota" in campos:
        d["nota"] = " ".join(str(campos.get("nota") or "").split())[:300] or None
    return d


def salvar_modelo(con: sqlite3.Connection, mid: Optional[int], campos: Dict, quem: str,
                  agora: Optional[dt.datetime] = None) -> int:
    d = validar_modelo(campos)
    agora_txt = db.agora_txt(agora)
    dup = con.execute("SELECT id FROM modelos_obrigacao WHERE departamento = ? AND nome = ? AND id <> ?",
                      (d["departamento"], d["nome"], mid or 0)).fetchone()
    if dup:
        raise ErroCarteira(f"Já existe a obrigação '{d['nome']}' neste setor.")
    if mid is None:
        cur = con.execute(f"INSERT INTO modelos_obrigacao ({', '.join(d)}, criado_em, criado_por) "
                          f"VALUES ({', '.join('?' * len(d))}, ?, ?)", (*d.values(), agora_txt, quem))
        return cur.lastrowid
    if con.execute("SELECT 1 FROM modelos_obrigacao WHERE id = ?", (mid,)).fetchone() is None:
        raise ErroCarteira("Obrigação não encontrada.")
    sets = ", ".join(f"{k} = ?" for k in d)
    con.execute(f"UPDATE modelos_obrigacao SET {sets}, atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                (*d.values(), agora_txt, quem, mid))
    return mid


def descrever_prazo(m) -> str:
    if not m["dia_prazo"]:
        return "sem prazo definido"
    quando = {0: "do mês da competência", 1: "do mês seguinte"}.get(m["meses_apos"], f"de {m['meses_apos']} meses depois")
    regra = {"MANTER": "", "ANTECIPAR": " (antecipa se não for dia útil)",
             "POSTERGAR": " (adia se não for dia útil)"}[m["dia_nao_util"]]
    return f"dia {m['dia_prazo']} {quando}{regra}"


# planilha para os coordenadores preencherem (e reimportar)
COLUNAS_PLANILHA = [("Setor", "departamento"), ("Obrigação", "nome"), ("Regimes", "regimes"),
                    ("Periodicidade", "periodicidade"), ("Mês da competência (anual)", "mes_anual"),
                    ("Dia do prazo", "dia_prazo"), ("Meses após a competência", "meses_apos"),
                    ("Se não for dia útil", "dia_nao_util"), ("Libera os outros setores", "libera_setores"),
                    ("Aguarda liberação do Fiscal", "aguarda_fiscal"), ("Ativa", "ativo")]


def planilha_modelos(con: sqlite3.Connection, departamento: Optional[str] = None) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Obrigações"
    ws.append([c for c, _ in COLUNAS_PLANILHA])
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="13315C")
        c.alignment = Alignment(wrap_text=True, vertical="center")
    larguras = [12, 40, 28, 14, 14, 10, 12, 18, 14, 16, 8]
    for i, w in enumerate(larguras, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    ws.row_dimensions[1].height = 34
    sim_nao = lambda v: "Sim" if v else "Não"  # noqa: E731
    for m in modelos(con, departamento):
        ws.append([m["departamento"], m["nome"], m["regimes"] or "TODOS", m["periodicidade"], m["mes_anual"],
                   m["dia_prazo"], m["meses_apos"], m["dia_nao_util"], sim_nao(m["libera_setores"]),
                   sim_nao(m["aguarda_fiscal"]), sim_nao(m["ativo"])])
    regras = [("A", '"FISCAL,CONTABIL,DP"'), ("D", '"MENSAL,TRIMESTRAL,ANUAL"'), ("H", '"MANTER,ANTECIPAR,POSTERGAR"'),
              ("I", '"Sim,Não"'), ("J", '"Sim,Não"'), ("K", '"Sim,Não"')]
    for col, lista in regras:
        dv = DataValidation(type="list", formula1=lista, allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}500")
    ws.freeze_panes = "C2"
    ajuda = wb.create_sheet("Como preencher")
    for linha in [
        ["Como preencher a planilha de obrigações (uma linha por obrigação)"],
        [],
        ["Setor", "FISCAL, CONTABIL ou DP."],
        ["Obrigação", "Nome como a equipe conhece (ex.: Lançamento de NF, Apuração, Folha de pagamento)."],
        ["Regimes", "Para quais regimes a obrigação vale: SIMPLES, PRESUMIDO, REAL, RET, PF_RURAL, separados por vírgula, ou TODOS."],
        ["Periodicidade", "MENSAL, TRIMESTRAL (competências de mar/jun/set/dez) ou ANUAL."],
        ["Mês da competência (anual)", "Só para ANUAL: mês da competência que gera a tarefa (1 a 12)."],
        ["Dia do prazo", "Dia de entrega (1 a 31). Informe o prazo usado pela equipe: o sistema não presume prazo legal."],
        ["Meses após a competência", "1 = mês seguinte à competência (ex.: competência 10/2026, entrega em 11/2026)."],
        ["Se não for dia útil", "MANTER, ANTECIPAR (dia útil anterior) ou POSTERGAR (próximo dia útil)."],
        ["Libera os outros setores", "Sim na obrigação do Fiscal que, concluída, libera Contábil e DP (ex.: Lançamento de NF)."],
        ["Aguarda liberação do Fiscal", "Sim nas obrigações do Contábil/DP que dependem do Fiscal."],
        ["Ativa", "Não = a obrigação deixa de gerar tarefas."],
    ]:
        ajuda.append(linha)
    ajuda["A1"].font = Font(bold=True, size=12)
    ajuda.column_dimensions["A"].width = 28
    ajuda.column_dimensions["B"].width = 110
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()


def importar_planilha_modelos(con: sqlite3.Connection, conteudo: bytes, quem: str, deps_permitidos: Iterable[str],
                              agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """Inclui/atualiza obrigações pela planilha (chave: setor + nome). Linhas de setores sem permissão são recusadas."""
    import openpyxl
    try:
        ws = openpyxl.load_workbook(io.BytesIO(conteudo), data_only=True).worksheets[0]
    except Exception as exc:
        raise ErroCarteira(f"Não foi possível abrir a planilha: {exc}") from None
    cab = [str(c.value or "").strip() for c in ws[1]]
    esperado = [c for c, _ in COLUNAS_PLANILHA]
    if cab[:len(esperado)] != esperado:
        raise ErroCarteira("A planilha não está no modelo (baixe a planilha de obrigações pelo sistema).")
    permitidos = set(deps_permitidos)
    linhas = []
    for n, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if not any(v not in (None, "") for v in row[:len(esperado)]):
            continue
        campos = {chave: row[i] for i, (_c, chave) in enumerate(COLUNAS_PLANILHA)}
        for k in ("libera_setores", "aguarda_fiscal", "ativo"):
            campos[k] = str(campos[k] or ("Sim" if k == "ativo" else "Não")).strip().lower() in ("sim", "s", "1", "true")
        campos["departamento"] = str(campos["departamento"] or "").strip().upper().replace("CONTÁBIL", "CONTABIL")
        try:
            d = validar_modelo(campos)
        except ErroCarteira as exc:
            raise ErroCarteira(f"Linha {n}: {exc}") from None
        if d["departamento"] not in permitidos:
            raise ErroCarteira(f"Linha {n}: sem permissão para alterar obrigações do setor {d['departamento']}.")
        linhas.append((d, campos["ativo"]))
    if not linhas:
        raise ErroCarteira("A planilha não tem obrigações preenchidas.")
    stats = {"novas": 0, "atualizadas": 0}
    agora_txt = db.agora_txt(agora)
    con.execute("BEGIN IMMEDIATE")
    try:
        for d, ativo in linhas:
            atual = con.execute("SELECT id FROM modelos_obrigacao WHERE departamento = ? AND nome = ?",
                                (d["departamento"], d["nome"])).fetchone()
            if atual is None:
                con.execute(f"INSERT INTO modelos_obrigacao ({', '.join(d)}, ativo, criado_em, criado_por) "
                            f"VALUES ({', '.join('?' * len(d))}, ?, ?, ?)", (*d.values(), int(ativo), agora_txt, quem))
                stats["novas"] += 1
            else:
                sets = ", ".join(f"{k} = ?" for k in d)
                con.execute(f"UPDATE modelos_obrigacao SET {sets}, ativo = ?, atualizado_em = ?, atualizado_por = ? "
                            "WHERE id = ?", (*d.values(), int(ativo), agora_txt, quem, atual["id"]))
                stats["atualizadas"] += 1
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return stats
