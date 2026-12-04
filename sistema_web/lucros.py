"""Distribuição de lucros com exportação para o ERP (Dep. Contábil > Cálculos), 26/11/2026.

Decisões do usuário (26/11/2026):
- Sócios cadastrados na ficha da empresa (Empresas e Carteira): nome, CPF/CNPJ, PF/PJ, participação; podem ser PF e PJ.
- Contas padrão POR EMPRESA, sugeridas pelo último uso (mês anterior); por sócio, a conta de Lucros a pagar e a de
  pagamento (banco) também vêm do último uso. Plano de contas de cada empresa carregado do balancete do ERP:
  com plano, a conta precisa existir e ser analítica; sem plano, exporta com aviso.
- Lançamento referente ao mês anterior, em DOIS lotes: provisão (último dia da competência: D Lucros acumulados pelo
  total, C Lucros a pagar por sócio) e pagamento (data do pagamento: D Lucros a pagar por sócio, C banco pelo líquido
  e C IRRF a recolher quando houver). Histórico padrão com o nome do sócio no complemento. Filial e centro de custo
  em branco (a equipe não usa / não sabe).
- IRRF digitado à mão por sócio (retenção automática fica para depois, a confirmar pelo Fiscal).

Arquivos (formatos conferidos em 26/11/2026):
- lanctos.txt: o mesmo da planilha "Importação de Lançamentos Contábeis.xlsm" (macro Gerar):
  dd/mm/aaaa;Débito;Crédito;1234,50;CódHistórico;Complemento;IniciaLote;Filial;CCDébito;CCCrédito, ANSI, CRLF.
- Reinf: conjunto "Rendimentos isentos - Excel" do ERP (leiaute 16130, Central de Soluções 11077): CSV com ';',
  vírgula decimal, sem cabeçalho, 18 campos; para beneficiário no Brasil só os 6 primeiros (competência, CPF/CNPJ,
  país, natureza 12001 Lucro e dividendo, valor, data). Só entram os sócios SEM IRRF (rendimento isento); com IRRF
  o pagamento é lançado no ERP (R-4010/R-4020) e aparece no aviso.
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import re
import sqlite3
from typing import Dict, List, Optional

from despesas_auto import util

from . import db

NATUREZA_LUCROS = "12001"          # Lucro e dividendo (tabela do próprio modelo do ERP)
CONTAS_EMPRESA = {"conta_lucros_acumulados": "Lucros acumulados (débito da provisão)",
                  "conta_lucros_pagar": "Lucros a pagar (crédito da provisão / débito do pagamento)",
                  "conta_banco": "Banco (crédito do pagamento)",
                  "conta_irrf": "IRRF a recolher (crédito, quando houver retenção)",
                  "historico": "Código do histórico padrão"}
LIMITE_AVISO_PF = 5_000_000        # R$ 50.000,00 em centavos: só AVISO (confirmar retenção com o Fiscal)


class ErroLucros(Exception):
    def __init__(self, erros):
        self.erros = [erros] if isinstance(erros, str) else list(erros)
        super().__init__("; ".join(self.erros))


# ------------------------------------------------------------------------------------------------ utilidades
def reais(c: int) -> str:
    s = f"{abs(c) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if c < 0 else "") + "R$ " + s


def valor_txt(c: int) -> str:
    """Formato do lanctos.txt / Reinf: sem milhar, vírgula decimal, 2 casas."""
    return f"{c // 100},{c % 100:02d}"


def centavos(texto) -> int:
    """'1.234,56' / '1234.56' / 1234.56 -> 123456."""
    if isinstance(texto, int):
        return texto
    s = re.sub(r"[R$\s]", "", str(texto or ""))
    if not s:
        return 0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        v = round(float(s) * 100)
    except ValueError as exc:
        raise ErroLucros(f"Valor inválido: {texto}") from exc
    return int(v)


def limpar_complemento(t: str) -> str:
    """Como a macro: ';' vira ',' e quebras de linha/tabulação viram espaço."""
    return re.sub(r"\s+", " ", (t or "").replace(";", ",")).strip()


def codigo(valor) -> str:
    c = util.codigo_conta(valor)
    return str(c) if c is not None else ""


def ultimo_dia(comp: str) -> dt.date:
    a, m = int(comp[:4]), int(comp[5:7])
    return dt.date(a, m, calendar.monthrange(a, m)[1])


def comp_br(comp: str) -> str:
    return f"{comp[5:7]}/{comp[:4]}"


# ------------------------------------------------------------------------------------------------ sócios
def socios(con: sqlite3.Connection, empresa: str, so_ativos: bool = False) -> list:
    return con.execute("SELECT * FROM socios WHERE empresa = ?" + (" AND ativo = 1" if so_ativos else "")
                       + " ORDER BY ativo DESC, nome COLLATE NOCASE", (empresa,)).fetchall()


def salvar_socio(con: sqlite3.Connection, empresa: str, campos: Dict, quem: str,
                 agora: Optional[dt.datetime] = None) -> int:
    nome = re.sub(r"\s+", " ", (campos.get("nome") or "")).strip()
    if len(nome) < 3:
        raise ErroLucros("Informe o nome do sócio.")
    doc, tipo, alerta = util.norm_documento(campos.get("documento") or "")
    if not doc or not tipo:
        raise ErroLucros("Informe um CPF (11 dígitos) ou CNPJ (14 dígitos).")
    if "dígito verificador" in alerta:
        raise ErroLucros(f"{tipo} com dígito verificador inválido.")
    pct = str(campos.get("participacao") or "").replace("%", "").strip()
    try:
        part = round(float(pct.replace(".", "").replace(",", ".") if "," in pct else pct or "0"), 4)
    except ValueError as exc:
        raise ErroLucros("Participação inválida.") from exc
    if not 0 <= part <= 100:
        raise ErroLucros("A participação precisa estar entre 0% e 100%.")
    ativo = 0 if str(campos.get("ativo") or "1") == "0" else 1      # sem o campo (cadastro novo) = ativo
    sid = campos.get("id")
    agora_txt = db.agora_txt(agora)
    outro = con.execute("SELECT id FROM socios WHERE empresa = ? AND documento = ? AND id <> ?",
                        (empresa, doc, int(sid or 0))).fetchone()
    if outro:
        raise ErroLucros("Já existe um sócio com este CPF/CNPJ nesta empresa.")
    tipo_s = "PF" if tipo == "CPF" else "PJ"
    if sid:
        con.execute("UPDATE socios SET nome = ?, documento = ?, tipo = ?, participacao = ?, ativo = ?, "
                    "atualizado_em = ?, atualizado_por = ? WHERE id = ? AND empresa = ?",
                    (nome, doc, tipo_s, f"{part:.4f}", ativo, agora_txt, quem, int(sid), empresa))
        return int(sid)
    cur = con.execute("INSERT INTO socios (empresa, nome, documento, tipo, participacao, ativo, atualizado_em, "
                      "atualizado_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      (empresa, nome, doc, tipo_s, f"{part:.4f}", ativo, agora_txt, quem))
    return cur.lastrowid


def soma_participacoes(lista) -> float:
    return round(sum(float(s["participacao"]) for s in lista if s["ativo"]), 4)


# ------------------------------------------------------------------------------------------------ contas
def contas_padrao(con: sqlite3.Connection, empresa: str) -> Dict[str, str]:
    r = con.execute("SELECT * FROM lucros_contas WHERE empresa = ?", (empresa,)).fetchone()
    return {k: (r[k] or "") if r else "" for k in CONTAS_EMPRESA}


def salvar_contas(con: sqlite3.Connection, empresa: str, campos: Dict, quem: str,
                  agora: Optional[dt.datetime] = None) -> Dict[str, str]:
    novos = {}
    for k in CONTAS_EMPRESA:
        bruto = (campos.get(k) or "").strip()
        v = codigo(bruto)
        if bruto and not v:
            raise ErroLucros(f"{CONTAS_EMPRESA[k]}: use só o código numérico (reduzido) do ERP.")
        novos[k] = v
    erros = [f"{CONTAS_EMPRESA[k]}: {m}" for k in CONTAS_EMPRESA if k != "historico" and novos[k]
             for m in [checar_conta(con, empresa, novos[k])] if m]
    if erros:
        raise ErroLucros(erros)
    con.execute("INSERT INTO lucros_contas (empresa, conta_lucros_acumulados, conta_lucros_pagar, conta_banco, "
                "conta_irrf, historico, atualizado_em, atualizado_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(empresa) DO UPDATE SET conta_lucros_acumulados = excluded.conta_lucros_acumulados, "
                "conta_lucros_pagar = excluded.conta_lucros_pagar, conta_banco = excluded.conta_banco, "
                "conta_irrf = excluded.conta_irrf, historico = excluded.historico, "
                "atualizado_em = excluded.atualizado_em, atualizado_por = excluded.atualizado_por",
                (empresa, *[novos[k] for k in CONTAS_EMPRESA], db.agora_txt(agora), quem))
    return novos


# ------------------------------------------------------------------------------------------------ plano de contas
def carregar_plano(con: sqlite3.Connection, empresa: str, contas: Dict, arquivo: str, quem: str,
                   agora: Optional[dt.datetime] = None) -> int:
    """Substitui o plano da empresa pelo do balancete (leitores.parse_balancete)."""
    if not contas:
        raise ErroLucros("Nenhuma conta encontrada no arquivo.")
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("DELETE FROM planos_contas WHERE empresa = ?", (empresa,))
        con.executemany("INSERT INTO planos_contas (empresa, codigo, classificacao, descricao, analitica) "
                        "VALUES (?, ?, ?, ?, ?)",
                        [(empresa, str(c.codigo), c.classificacao, c.descricao, 1 if c.analitica else 0)
                         for c in contas.values()])
        con.execute("INSERT INTO planos_contas_cargas (empresa, carregado_em, por, arquivo, contas) "
                    "VALUES (?, ?, ?, ?, ?) ON CONFLICT(empresa) DO UPDATE SET carregado_em = excluded.carregado_em, "
                    "por = excluded.por, arquivo = excluded.arquivo, contas = excluded.contas",
                    (empresa, db.agora_txt(agora), quem, arquivo, len(contas)))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(contas)


def plano_info(con: sqlite3.Connection, empresa: str):
    return con.execute("SELECT * FROM planos_contas_cargas WHERE empresa = ?", (empresa,)).fetchone()


def checar_conta(con: sqlite3.Connection, empresa: str, cod: str) -> str:
    """'' se a conta serve (ou se a empresa não tem plano carregado); senão o motivo."""
    if not plano_info(con, empresa):
        return ""
    c = con.execute("SELECT * FROM planos_contas WHERE empresa = ? AND codigo = ?", (empresa, cod)).fetchone()
    if c is None:
        return f"conta {cod} não existe no plano de contas da empresa"
    if not c["analitica"]:
        return f"conta {cod} ({c['descricao']}) é sintética; use uma conta analítica"
    return ""


def descricao_conta(con: sqlite3.Connection, empresa: str, cod: str) -> str:
    c = con.execute("SELECT descricao FROM planos_contas WHERE empresa = ? AND codigo = ?", (empresa, cod)).fetchone()
    return c["descricao"] if c else ""


# ------------------------------------------------------------------------------------------------ tela
def dados_tela(con: sqlite3.Connection, empresa: str) -> Dict:
    e = con.execute("SELECT cnpj, nome, apelido, codigo FROM empresas WHERE cnpj = ?", (empresa,)).fetchone()
    padrao = contas_padrao(con, empresa)
    lista = socios(con, empresa, so_ativos=True)
    plano = plano_info(con, empresa)
    hist = con.execute("SELECT id, competencia, data_pagamento, total, criado_em, criado_por FROM distribuicoes_lucros "
                       "WHERE empresa = ? ORDER BY id DESC LIMIT 12", (empresa,)).fetchall()
    descr = {}
    if plano:
        for r in con.execute("SELECT codigo, descricao FROM planos_contas WHERE empresa = ? AND analitica = 1",
                             (empresa,)):
            descr[r["codigo"]] = r["descricao"]
    return {
        "empresa": {"cnpj": e["cnpj"], "nome": e["apelido"] or e["nome"], "codigo": e["codigo"]} if e else None,
        "contas": padrao,
        "socios": [{"id": s["id"], "nome": s["nome"], "documento": s["documento"], "tipo": s["tipo"],
                    "participacao": float(s["participacao"]),
                    "conta_lucros_pagar": s["conta_lucros_pagar"] or padrao["conta_lucros_pagar"],
                    "conta_banco": s["conta_banco"] or padrao["conta_banco"]} for s in lista],
        "soma_participacoes": soma_participacoes(lista),
        "plano": {"contas": plano["contas"], "carregado_em": plano["carregado_em"]} if plano else None,
        "descricoes": descr,
        "historico": [dict(h, total_txt=reais(int(h["total"]))) for h in hist],
    }


# ------------------------------------------------------------------------------------------------ validação
def validar(con: sqlite3.Connection, p: Dict) -> Dict:
    """Confere tudo no servidor (a tela só ajuda). Devolve a distribuição normalizada ou lança ErroLucros."""
    erros: List[str] = []
    avisos: List[str] = []
    empresa = str(p.get("empresa") or "")
    e = con.execute("SELECT * FROM empresas WHERE cnpj = ? AND ativa = 1", (empresa,)).fetchone()
    if e is None:
        raise ErroLucros("Escolha uma empresa ativa.")
    comp = str(p.get("competencia") or "")
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", comp):
        erros.append("Competência inválida (use mês/ano).")
    try:
        pag = dt.date.fromisoformat(str(p.get("data_pagamento") or ""))
    except ValueError:
        pag = None
        erros.append("Informe a data do pagamento.")
    total = centavos(p.get("total"))
    if total <= 0:
        erros.append("Informe o lucro a distribuir.")
    contas = {k: codigo(p.get(k)) for k in ("conta_lucros_acumulados", "conta_irrf")}
    historico = codigo(p.get("historico")) if str(p.get("historico") or "").strip() else ""
    if str(p.get("historico") or "").strip() and not historico:
        erros.append("Histórico padrão: use o código numérico do ERP.")
    if not contas["conta_lucros_acumulados"]:
        erros.append("Informe a conta de Lucros acumulados (débito da provisão).")
    cadastro = {s["id"]: s for s in socios(con, empresa, so_ativos=True)}
    linhas = []
    for i, s in enumerate(p.get("socios") or [], start=1):
        sid = int(s.get("id") or 0)
        cad = cadastro.get(sid)
        if cad is None:
            erros.append(f"Linha {i}: sócio não cadastrado (ou inativo) nesta empresa.")
            continue
        valor, irrf = centavos(s.get("valor")), centavos(s.get("irrf"))
        if valor < 0 or irrf < 0:
            erros.append(f"{cad['nome']}: valores não podem ser negativos.")
        if valor == 0:
            continue
        if irrf > valor:
            erros.append(f"{cad['nome']}: o IRRF não pode ser maior que o valor distribuído.")
        lp, banco = codigo(s.get("conta_lucros_pagar")), codigo(s.get("conta_banco"))
        if not lp:
            erros.append(f"{cad['nome']}: informe a conta de Lucros a pagar (débito).")
        if not banco and valor - irrf > 0:
            erros.append(f"{cad['nome']}: informe a conta de pagamento (crédito).")
        if irrf and not contas["conta_irrf"]:
            erros.append("Há IRRF informado: preencha a conta de IRRF a recolher.")
        if cad["tipo"] == "PF" and valor > LIMITE_AVISO_PF and not irrf:
            avisos.append(f"{cad['nome']}: pagamento acima de R$ 50.000,00 no mês a pessoa física sem IRRF "
                          "informado; confirme com o Fiscal se há retenção.")
        linhas.append({"id": sid, "nome": cad["nome"], "documento": cad["documento"], "tipo": cad["tipo"],
                       "participacao": float(cad["participacao"]), "valor": valor, "irrf": irrf,
                       "conta_lucros_pagar": lp, "conta_banco": banco})
    if not linhas and not erros:
        erros.append("Nenhum sócio com valor a distribuir.")
    soma = sum(l["valor"] for l in linhas)
    if linhas and soma != total:
        erros.append(f"A soma dos sócios ({reais(soma)}) é diferente do lucro a distribuir ({reais(total)}).")
    for cod, rotulo in [(contas["conta_lucros_acumulados"], "Lucros acumulados"), (contas["conta_irrf"], "IRRF")] + \
            [(l["conta_lucros_pagar"], f"{l['nome']} (débito)") for l in linhas] + \
            [(l["conta_banco"], f"{l['nome']} (crédito)") for l in linhas]:
        m = checar_conta(con, empresa, cod) if cod else ""
        if m and f"{rotulo}: {m}" not in erros:
            erros.append(f"{rotulo}: {m}")
    if not plano_info(con, empresa):
        avisos.append("A empresa não tem plano de contas carregado: as contas não foram validadas.")
    if pag and comp and re.fullmatch(r"\d{4}-\d{2}", comp) and pag < ultimo_dia(comp):
        avisos.append("A data do pagamento é anterior ao fim da competência.")
    if erros:
        raise ErroLucros(list(dict.fromkeys(erros)))
    anterior = con.execute("SELECT id, criado_em, criado_por FROM distribuicoes_lucros WHERE empresa = ? AND "
                           "competencia = ? ORDER BY id DESC LIMIT 1", (empresa, comp)).fetchone()
    return {"empresa": empresa, "empresa_nome": e["apelido"] or e["nome"], "competencia": comp,
            "data_pagamento": pag.isoformat(), "total": total, "historico": historico, **contas,
            "socios": linhas, "avisos": avisos,
            "anterior": dict(anterior) if anterior else None}


# ------------------------------------------------------------------------------------------------ arquivos
def _linha(data: dt.date, deb: str, cred: str, valor: int, hist: str, compl: str, lote: bool) -> str:
    return ";".join([f"{data:%d/%m/%Y}", deb, cred, valor_txt(valor), hist, limpar_complemento(compl)[:200],
                     "1" if lote else "", "", "", ""])


def lancamentos(d: Dict) -> List[Dict]:
    """Os dois lotes (provisão e pagamento) como linhas; serve para o arquivo e para a tela."""
    fim = ultimo_dia(d["competencia"])
    pag = dt.date.fromisoformat(d["data_pagamento"])
    cb = comp_br(d["competencia"])
    out = [{"lote": "Provisão", "data": fim, "deb": d["conta_lucros_acumulados"], "cred": "", "valor": d["total"],
            "compl": f"PROVISAO DE LUCROS A DISTRIBUIR {cb}", "inicia": True}]
    for s in d["socios"]:
        out.append({"lote": "Provisão", "data": fim, "deb": "", "cred": s["conta_lucros_pagar"], "valor": s["valor"],
                    "compl": f"PROVISAO DE LUCROS A DISTRIBUIR {cb} - {s['nome']}", "inicia": False})
    primeiro = True
    for s in d["socios"]:
        out.append({"lote": "Pagamento", "data": pag, "deb": s["conta_lucros_pagar"], "cred": "", "valor": s["valor"],
                    "compl": f"PAGTO DE LUCROS DISTRIBUIDOS {cb} - {s['nome']}", "inicia": primeiro})
        primeiro = False
        if s["valor"] - s["irrf"] > 0:
            out.append({"lote": "Pagamento", "data": pag, "deb": "", "cred": s["conta_banco"],
                        "valor": s["valor"] - s["irrf"], "compl": f"PAGTO DE LUCROS DISTRIBUIDOS {cb} - {s['nome']}",
                        "inicia": False})
        if s["irrf"]:
            out.append({"lote": "Pagamento", "data": pag, "deb": "", "cred": d["conta_irrf"], "valor": s["irrf"],
                        "compl": f"IRRF S/ LUCROS DISTRIBUIDOS {cb} - {s['nome']}", "inicia": False})
    return out


def gerar_lanctos(d: Dict) -> bytes:
    linhas = [_linha(l["data"], l["deb"], l["cred"], l["valor"], d["historico"], l["compl"], l["inicia"])
              for l in lancamentos(d)]
    # confere os lotes: débitos = créditos
    for lote in ("Provisão", "Pagamento"):
        ls = [l for l in lancamentos(d) if l["lote"] == lote]
        if sum(l["valor"] for l in ls if l["deb"]) != sum(l["valor"] for l in ls if l["cred"]):
            raise ErroLucros(f"O lote de {lote.lower()} não fecha (débitos diferentes dos créditos).")
    return ("\r\n".join(linhas) + "\r\n").encode("cp1252", errors="replace")


def gerar_reinf(d: Dict):
    """(conteúdo do CSV ou None, sócios que ficaram fora). Competência da Reinf = mês seguinte ao trimestre do
    pagamento (Central de Soluções 10876/11077: distribuições de 01-03 -> competência 04; 04-06 -> 07; 07-09 -> 10;
    10-12 -> 01 do ano seguinte; a competência é a da entrega e a data do rendimento é a do fato gerador)."""
    pag = dt.date.fromisoformat(d["data_pagamento"])
    linhas, fora = [], []
    for s in d["socios"]:
        if s["irrf"]:
            fora.append(s)
            continue
        campos = [f"01/{competencia_reinf(pag)}", s["documento"], "BRASIL", NATUREZA_LUCROS, valor_txt(s["valor"]),
                  f"{pag:%d/%m/%Y}"] + [""] * 12
        linhas.append(";".join(campos))
    conteudo = ("\r\n".join(linhas) + "\r\n").encode("cp1252", errors="replace") if linhas else None
    return conteudo, fora


def competencia_reinf(pag: dt.date) -> str:
    """'MM/AAAA' da competência da EFD-Reinf para lucros pagos em 'pag' (trimestral; ver gerar_reinf)."""
    m = ((pag.month - 1) // 3 + 1) * 3 + 1
    return f"01/{pag.year + 1}" if m == 13 else f"{m:02d}/{pag.year}"


def salvar(con: sqlite3.Connection, d: Dict, quem: str, agora: Optional[dt.datetime] = None) -> int:
    """Grava a distribuição exportada e atualiza as sugestões (contas da empresa e de cada sócio)."""
    txt = gerar_lanctos(d)
    reinf, _fora = gerar_reinf(d)
    agora_txt = db.agora_txt(agora)
    con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute("INSERT INTO distribuicoes_lucros (empresa, competencia, data_pagamento, total, dados, "
                          "lanctos, reinf, criado_em, criado_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (d["empresa"], d["competencia"], d["data_pagamento"], str(d["total"]),
                           json.dumps({k: v for k, v in d.items() if k != "anterior"}, ensure_ascii=False),
                           txt, reinf, agora_txt, quem))
        did = cur.lastrowid
        _evento(con, did, d["empresa"], quem, "EXPORTOU", f"{comp_br(d['competencia'])} · {reais(d['total'])}"
                + ("" if reinf else " · sem CSV da Reinf"), agora_txt)
        # reexportação (04/12/2026): o lote anterior da competência ainda sem nenhuma importação é descartado
        for r in con.execute("SELECT id FROM distribuicoes_lucros WHERE empresa = ? AND competencia = ? AND id <> ? "
                             "AND descartada_em IS NULL AND lanctos_importado_em IS NULL AND reinf_importado_em IS NULL",
                             (d["empresa"], d["competencia"], did)).fetchall():
            _descartar(con, r["id"], d["empresa"], f"substituído pelo lote nº {did}", quem, agora_txt)
        atual = contas_padrao(con, d["empresa"])
        primeiro = d["socios"][0]
        con.execute("INSERT INTO lucros_contas (empresa, conta_lucros_acumulados, conta_lucros_pagar, conta_banco, "
                    "conta_irrf, historico, atualizado_em, atualizado_por) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(empresa) DO UPDATE SET conta_lucros_acumulados = excluded.conta_lucros_acumulados, "
                    "conta_lucros_pagar = excluded.conta_lucros_pagar, conta_banco = excluded.conta_banco, "
                    "conta_irrf = excluded.conta_irrf, historico = excluded.historico, "
                    "atualizado_em = excluded.atualizado_em, atualizado_por = excluded.atualizado_por",
                    (d["empresa"], d["conta_lucros_acumulados"],
                     atual["conta_lucros_pagar"] or primeiro["conta_lucros_pagar"],
                     atual["conta_banco"] or primeiro["conta_banco"], d["conta_irrf"] or atual["conta_irrf"],
                     d["historico"], agora_txt, quem))
        for s in d["socios"]:
            con.execute("UPDATE socios SET conta_lucros_pagar = ?, conta_banco = ? WHERE id = ?",
                        (s["conta_lucros_pagar"], s["conta_banco"] or None, s["id"]))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return did


def distribuicao(con: sqlite3.Connection, did: int):
    r = con.execute("SELECT * FROM distribuicoes_lucros WHERE id = ?", (did,)).fetchone()
    if r is None:
        return None
    d = json.loads(r["dados"])
    d.update(id=r["id"], criado_em=r["criado_em"], criado_por=r["criado_por"], lanctos=r["lanctos"],
             reinf=r["reinf"], **{k: r[k] for k in _CAMPOS_IMPORT})
    d["empresa_nome"] = d.get("empresa_nome") or _nome_empresa(con, r["empresa"])
    d["situacao"] = situacao_lote(r)
    return d


# ------------------------------------------------------------------------- importação no ERP (04/12/2026)
# Pedido do usuário: ligar a distribuição à etapa "Reinf / Distribuição de Lucros" (marca [Lucros]), registrar quando
# o lanctos.txt foi importado na Contabilidade e o CSV da Reinf no Escrita Fiscal (quem/quando; desfazer fica no
# histórico somente-inclusão) e listar os lotes na ficha da empresa. O envio é manual, por arquivo: a API do ERP
# está em espera (respostas da fornecedor do ERP), então nada é enviado sozinho.
_CAMPOS_IMPORT = ("lanctos_importado_em", "lanctos_importado_por", "reinf_importado_em", "reinf_importado_por",
                  "descartada_em", "descartada_por", "motivo_descarte")
ACOES_EV = {"EXPORTOU": "Exportou", "LANCTOS_IMPORTADO": "Lançamentos importados na Contabilidade",
            "LANCTOS_DESFEITO": "Desfez: lançamentos importados", "REINF_IMPORTADA": "Reinf importada no Escrita Fiscal",
            "REINF_DESFEITA": "Desfez: Reinf importada", "DESCARTOU": "Descartou o lote"}
SITUACOES_LOTE = {"DESCARTADA": "Descartado", "IMPORTADA": "Importado no ERP", "PARCIAL": "Importação parcial",
                  "PENDENTE": "Falta importar"}


def _nome_empresa(con, cnpj: str) -> str:
    e = con.execute("SELECT nome, apelido FROM empresas WHERE cnpj = ?", (cnpj,)).fetchone()
    return (e["apelido"] or e["nome"]) if e else cnpj


def situacao_lote(r) -> str:
    if r["descartada_em"]:
        return "DESCARTADA"
    falta = [not r["lanctos_importado_em"], bool(r["reinf"]) and not r["reinf_importado_em"]]
    if not any(falta):
        return "IMPORTADA"
    return "PARCIAL" if r["lanctos_importado_em"] or r["reinf_importado_em"] else "PENDENTE"


def _evento(con, did: int, empresa: str, quem: str, acao: str, detalhe: str, agora_txt: str) -> None:
    con.execute("INSERT INTO distribuicao_lucros_eventos (distribuicao_id, empresa, data_hora, usuario, acao, detalhe) "
                "VALUES (?, ?, ?, ?, ?, ?)", (did, empresa, agora_txt, quem, acao, detalhe or None))


def _descartar(con, did: int, empresa: str, motivo: str, quem: str, agora_txt: str) -> None:
    con.execute("UPDATE distribuicoes_lucros SET descartada_em = ?, descartada_por = ?, motivo_descarte = ? "
                "WHERE id = ? AND descartada_em IS NULL", (agora_txt, quem, motivo, did))
    _evento(con, did, empresa, quem, "DESCARTOU", motivo, agora_txt)


def _lote(con, did: int):
    r = con.execute("SELECT * FROM distribuicoes_lucros WHERE id = ?", (did,)).fetchone()
    if r is None:
        raise ErroLucros("Distribuição não encontrada.")
    if r["descartada_em"]:
        raise ErroLucros("Este lote foi descartado: não muda mais.")
    return r


def marcar_importacao(con: sqlite3.Connection, did: int, acao: str, quem: str,
                      agora: Optional[dt.datetime] = None) -> str:
    """acao: LANCTOS / REINF (marca) ou DESFAZER_LANCTOS / DESFAZER_REINF. Transação de quem chama."""
    r = _lote(con, did)
    alvo = acao.replace("DESFAZER_", "")
    if alvo not in ("LANCTOS", "REINF"):
        raise ErroLucros("Ação inválida.")
    if alvo == "REINF" and not r["reinf"]:
        raise ErroLucros("Este lote não tem CSV da Reinf (todos os sócios com IRRF).")
    col = "lanctos" if alvo == "LANCTOS" else "reinf"
    desfazer = acao.startswith("DESFAZER_")
    if bool(r[f"{col}_importado_em"]) != desfazer:
        raise ErroLucros("Já está assim. Recarregue a página.")
    agora_txt = db.agora_txt(agora)
    con.execute(f"UPDATE distribuicoes_lucros SET {col}_importado_em = ?, {col}_importado_por = ? WHERE id = ?",
                (None if desfazer else agora_txt, None if desfazer else quem, did))
    ev = {("LANCTOS", False): "LANCTOS_IMPORTADO", ("LANCTOS", True): "LANCTOS_DESFEITO",
          ("REINF", False): "REINF_IMPORTADA", ("REINF", True): "REINF_DESFEITA"}[(alvo, desfazer)]
    _evento(con, did, r["empresa"], quem, ev, None, agora_txt)
    return ACOES_EV[ev] + "."


def descartar(con: sqlite3.Connection, did: int, motivo: str, quem: str, agora: Optional[dt.datetime] = None) -> None:
    r = _lote(con, did)
    motivo = " ".join((motivo or "").split())[:300]
    if len(motivo) < 5:
        raise ErroLucros("Informe o motivo do descarte.")
    if r["lanctos_importado_em"] or r["reinf_importado_em"]:
        raise ErroLucros("Há importação marcada neste lote: desfaça a marcação antes (e estorne no ERP, se for o "
                         "caso).")
    _descartar(con, did, r["empresa"], motivo, quem, db.agora_txt(agora))


def lotes(con: sqlite3.Connection, empresa: str, competencia: Optional[str] = None) -> List[Dict]:
    sql, args = ("SELECT id, empresa, competencia, data_pagamento, total, criado_em, criado_por, reinf IS NOT NULL "
                 "tem_reinf, " + ", ".join(_CAMPOS_IMPORT) + " FROM distribuicoes_lucros WHERE empresa = ?"), [empresa]
    if competencia:
        sql += " AND competencia = ?"
        args.append(competencia)
    saida = []
    for r in con.execute(sql + " ORDER BY competencia DESC, id DESC", args):
        d = dict(r)
        d["reinf"] = r["tem_reinf"]
        d["situacao"] = situacao_lote(d)
        d["situacao_rotulo"] = SITUACOES_LOTE[d["situacao"]]
        d["total_txt"] = reais(int(r["total"]))
        saida.append(d)
    return saida


def pendencias_importacao(con: sqlite3.Connection, empresa: str, competencia: str) -> List[str]:
    """O que falta importar no ERP nos lotes válidos da competência (vazio = pode concluir a etapa)."""
    faltas = []
    for d in lotes(con, empresa, competencia):
        if d["situacao"] in ("DESCARTADA", "IMPORTADA"):
            continue
        f = (["lanctos.txt"] if not d["lanctos_importado_em"] else []) \
            + (["Reinf"] if d["reinf"] and not d["reinf_importado_em"] else [])
        faltas.append(f"lote nº {d['id']} ({' e '.join(f)})")
    return faltas


def eventos(con: sqlite3.Connection, did: int) -> list:
    return con.execute("SELECT * FROM distribuicao_lucros_eventos WHERE distribuicao_id = ? ORDER BY id",
                       (did,)).fetchall()


def concluir_etapa_se_pronto(con: sqlite3.Connection, empresa: str, competencia: str, usuario,
                             agora: Optional[dt.datetime] = None) -> str:
    """Tudo importado: conclui a etapa [Lucros] pendente da tarefa aberta (se quem marcou pode mexer nas etapas)."""
    from . import etapas, tarefas
    if pendencias_importacao(con, empresa, competencia):
        return ""
    r = con.execute("SELECT te.id, te.tarefa_id FROM tarefa_etapas te JOIN tarefas t ON t.id = te.tarefa_id "
                    "WHERE t.empresa = ? AND t.competencia = ? AND t.departamento = 'CONTABIL' AND t.arquivada_em IS "
                    "NULL AND te.lucros = 1 AND te.situacao = 'PENDENTE'", (empresa, competencia)).fetchone()
    if r is None:
        return ""
    t = tarefas.tarefa(con, r["tarefa_id"], (agora or dt.datetime.now()).date())
    if not etapas.pode_mexer(t, usuario):
        return ""
    try:
        etapas.executar(con, t, r["id"], "CONCLUIR", usuario, "distribuição de lucros importada no ERP", agora)
    except etapas.ErroEtapa:      # ex.: etapa aguardando o Fiscal
        return ""
    return " Etapa \"Reinf / Distribuição de Lucros\" concluída."
