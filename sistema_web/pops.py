"""Central de Ajuda e POPs (Procedimentos Operacionais Padrão), 26/11/2026.

Decisões do usuário (26/11/2026): só o Admin cria/edita; cada colaborador vê os POPs do próprio setor (mais os
gerais, que são o uso comum do Sistema); histórico de versões; sem checklist interativo (só o passo a passo);
vídeos e prints só por link; menu próprio "Ajuda / POPs" + atalho "Ajuda desta tela" nos módulos; etapas da
esteira com "Como fazer". Conteúdo dos POPs do ERP: só de documentos internos e páginas oficiais (nada
inventado); entram como RASCUNHO até o Admin revisar e marcar VIGENTE.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
from typing import Dict, Iterable, List, Optional

from despesas_auto import util

from . import auth, db

SETORES = {"CONTABIL": "Dep. Contábil", "FISCAL": "Dep. Fiscal", "DP": "Dep. Pessoal", "GERAL": "Geral (todos)"}
SISTEMAS = {"SISTEMA": "Sistema de Gestão Contábil e Fiscal", "ERP": "ERP", "AMBOS": "Sistema + ERP",
            "OUTRO": "Portais / outros"}
PERIODICIDADES = {"DIARIA": "Diária", "SEMANAL": "Semanal", "MENSAL": "Mensal", "TRIMESTRAL": "Trimestral",
                  "ANUAL": "Anual", "SOB_DEMANDA": "Sob demanda"}
SITUACOES = {"RASCUNHO": "Rascunho – a revisar", "VIGENTE": "Vigente", "ARQUIVADO": "Arquivado"}
CAMPOS_TEXTO = ("objetivo", "prerequisitos", "passos", "atencao", "conferencia", "links", "fontes", "telas",
                "etapas", "palavras")
CAMPOS = ("codigo", "titulo", "setor", "sistema", "periodicidade", "situacao", "revisado_em", "proxima_revisao",
          *CAMPOS_TEXTO)


class ErroPOP(Exception):
    pass


def setores_visiveis(usuario) -> Optional[List[str]]:
    """None = todos (Admin); colaborador: o próprio setor + Geral."""
    if usuario["perfil"] == auth.ADMIN:
        return None
    return [usuario["departamento"], "GERAL"]


def _filtro_visivel(usuario, alias: str = "") -> tuple:
    vis = setores_visiveis(usuario)
    p = f"{alias}." if alias else ""
    if vis is None:
        return "", []
    return f" AND {p}setor IN ({','.join('?' * len(vis))}) AND {p}situacao <> 'ARQUIVADO'", list(vis)


def pode_ver(usuario, pop) -> bool:
    vis = setores_visiveis(usuario)
    return vis is None or (pop["setor"] in vis and pop["situacao"] != "ARQUIVADO")


def buscar(con: sqlite3.Connection, usuario, termo: str = "", setor: str = "", sistema: str = "",
           situacao: str = "") -> list:
    where, args = _filtro_visivel(usuario)
    if setor in SETORES:
        where += " AND setor = ?"
        args.append(setor)
    if sistema in SISTEMAS:
        where += " AND sistema = ?"
        args.append(sistema)
    if situacao in SITUACOES:
        where += " AND situacao = ?"
        args.append(situacao)
    linhas = con.execute(f"SELECT * FROM pops WHERE 1=1{where} ORDER BY setor, codigo", args).fetchall()
    tokens = util.tokens(termo)
    if not tokens:
        return linhas
    out = []
    for r in linhas:   # busca sem acento/maiúscula em todos os textos; título e código pesam mais
        alvo = util.norm_txt(" ".join(str(r[c] or "") for c in ("codigo", "titulo", "palavras")))
        corpo = util.norm_txt(" ".join(str(r[c] or "") for c in ("objetivo", "prerequisitos", "passos", "atencao")))
        if all(t in alvo or t in corpo for t in tokens):
            out.append((sum(2 if t in alvo else 1 for t in tokens), r))
    return [r for _n, r in sorted(out, key=lambda x: (-x[0], x[1]["codigo"]))]


def pop(con: sqlite3.Connection, pid: int):
    return con.execute("SELECT * FROM pops WHERE id = ?", (pid,)).fetchone()


def da_tela(con: sqlite3.Connection, usuario, endpoint: Optional[str]) -> list:
    """POPs ligados à tela atual (atalho 'Ajuda desta tela')."""
    if not endpoint:
        return []
    where, args = _filtro_visivel(usuario)
    return [r for r in con.execute(f"SELECT id, codigo, titulo, telas FROM pops WHERE telas LIKE ?{where} "
                                   "ORDER BY codigo", [f"%{endpoint}%", *args]).fetchall()
            if endpoint in [t.strip() for t in (r["telas"] or "").split(",")]]


def por_etapa(con: sqlite3.Connection, usuario, incluir_rascunhos: bool = False) -> Dict[str, int]:
    """nome normalizado da etapa -> id do POP ('Como fazer' na tarefa)."""
    where, args = _filtro_visivel(usuario)
    mapa = {}
    situacoes = "situacao IN ('VIGENTE', 'RASCUNHO')" if incluir_rascunhos or usuario["perfil"] == auth.ADMIN else "situacao = 'VIGENTE'"
    linhas = con.execute(
        f"SELECT id, etapas, situacao FROM pops WHERE {situacoes} AND etapas IS NOT NULL AND etapas <> ''{where}",
        args,
    ).fetchall()
    # Um rascunho específico só serve para o Admin quando não há vigente para a etapa.
    linhas.sort(key=lambda r: (r["situacao"] != "VIGENTE",
                               sum(bool(n.strip()) for n in r["etapas"].splitlines()), r["id"]))
    for r in linhas:
        for nome in (r["etapas"] or "").splitlines():
            if nome.strip():
                mapa.setdefault(util.norm_txt(nome), r["id"])
    return mapa


# ------------------------------------------------------------------------------------------------ exibição
def itens(texto: Optional[str]) -> List[Dict]:
    """Uma linha = um item. '## Título' abre uma seção; linhas começando com '- ' são detalhe do item anterior."""
    out: List[Dict] = []
    for bruto in (texto or "").splitlines():
        l = bruto.rstrip()
        if not l.strip():
            continue
        if l.startswith("## "):
            out.append({"secao": l[3:].strip()})
        elif l.lstrip().startswith("- ") and out and "texto" in out[-1]:
            out[-1].setdefault("detalhes", []).append(l.lstrip()[2:].strip())
        else:
            out.append({"texto": re.sub(r"^\s*\d+[.)º°]?\s+", "", l).strip()})
    return out


def links(texto: Optional[str]) -> List[Dict]:
    """'Rótulo | https://...' (só http/https; caminhos de rede aparecem como texto para copiar)."""
    out = []
    for l in (texto or "").splitlines():
        if not l.strip():
            continue
        rotulo, _, url = l.partition("|") if "|" in l else ("", "", l)
        url = url.strip()
        out.append({"rotulo": (rotulo.strip() or url), "url": url if re.match(r"https?://", url, re.I) else ""})
    return out


# ------------------------------------------------------------------------------------------------ edição (Admin)
def validar(campos: Dict) -> Dict:
    d = {k: (campos.get(k) or "").strip() for k in CAMPOS}
    d["codigo"] = re.sub(r"\s+", "-", d["codigo"].upper())
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9\-_.]{1,29}", d["codigo"]):
        raise ErroPOP("Código inválido (ex.: POP-CTB-001; letras, números e hífen).")
    if len(d["titulo"]) < 5:
        raise ErroPOP("Informe o título da rotina.")
    for k, opcoes in (("setor", SETORES), ("sistema", SISTEMAS), ("periodicidade", PERIODICIDADES),
                      ("situacao", SITUACOES)):
        if d[k] not in opcoes:
            raise ErroPOP(f"Escolha {k} válido.")
    if not itens(d["passos"]):
        raise ErroPOP("Informe o passo a passo (um passo por linha).")
    for k in ("revisado_em", "proxima_revisao"):
        if d[k]:
            try:
                dt.date.fromisoformat(d[k])
            except ValueError as exc:
                raise ErroPOP("Data inválida.") from exc
    d["telas"] = ",".join(t.strip() for t in re.split(r"[,\s]+", d["telas"]) if t.strip())
    return d


def salvar(con: sqlite3.Connection, pid: Optional[int], campos: Dict, quem: str, motivo: str = "",
           agora: Optional[dt.datetime] = None) -> int:
    d = validar(campos)
    outro = con.execute("SELECT id FROM pops WHERE codigo = ? AND id <> ?", (d["codigo"], pid or 0)).fetchone()
    if outro:
        raise ErroPOP(f"Já existe um POP com o código {d['codigo']}.")
    agora_txt = db.agora_txt(agora)
    cols = list(CAMPOS)
    con.execute("BEGIN IMMEDIATE")
    try:
        if pid:
            atual = pop(con, pid)
            if atual is None:
                raise ErroPOP("POP não encontrado.")
            mudou = any((atual[c] or "") != (d[c] or "") for c in cols)
            if not mudou:
                con.execute("COMMIT")
                return pid
            versao = atual["versao"] + 1
            con.execute(f"UPDATE pops SET {', '.join(f'{c} = ?' for c in cols)}, versao = ?, atualizado_em = ?, "
                        "atualizado_por = ? WHERE id = ?", (*[d[c] or None for c in cols], versao, agora_txt, quem, pid))
        else:
            versao = 1
            pid = con.execute(f"INSERT INTO pops ({', '.join(cols)}, versao, criado_em, criado_por, atualizado_em, "
                              f"atualizado_por) VALUES ({', '.join('?' * len(cols))}, 1, ?, ?, ?, ?)",
                              (*[d[c] or None for c in cols], agora_txt, quem, agora_txt, quem)).lastrowid
        con.execute("INSERT INTO pop_versoes (pop_id, versao, dados, em, por, motivo) VALUES (?, ?, ?, ?, ?, ?)",
                    (pid, versao, json.dumps(d, ensure_ascii=False), agora_txt, quem, motivo.strip()[:300] or None))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return pid


def versoes(con: sqlite3.Connection, pid: int) -> list:
    return con.execute("SELECT id, versao, em, por, motivo FROM pop_versoes WHERE pop_id = ? ORDER BY versao DESC",
                       (pid,)).fetchall()


def versao(con: sqlite3.Connection, pid: int, v: int) -> Optional[Dict]:
    r = con.execute("SELECT * FROM pop_versoes WHERE pop_id = ? AND versao = ?", (pid, v)).fetchone()
    if r is None:
        return None
    d = json.loads(r["dados"])
    d.update(versao=r["versao"], em=r["em"], por=r["por"], motivo=r["motivo"])
    return d


# autores das cargas automáticas: POP com outro autor foi editado por alguém pela tela e nunca é sobrescrito
AUTORES_CARGA = ("carga inicial (POPs)", "Sistema (atualização)", "Sistema (carga)")


def _campos_da_fonte(p: Dict) -> Dict:
    campos = dict(p)
    for k in CAMPOS_TEXTO:
        if isinstance(campos.get(k), (list, tuple)):
            campos[k] = "\n".join(campos[k]) if k != "telas" else ",".join(campos[k])
    return campos


def aplicar_conferidos(con: sqlite3.Connection, lista: Iterable[Dict], codigos: Iterable[str], quem: str,
                       motivo: str, agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """POPs do próprio sistema conferidos com as telas: grava o texto da fonte e marca VIGENTE (revisado hoje, nova
    revisão em 6 meses). Cria os que faltam. Não toca em POP editado pela tela (autor fora de AUTORES_CARGA)."""
    agora = agora or dt.datetime.now()
    fonte = {p["codigo"]: p for p in lista}
    s = {"atualizados": 0, "criados": 0, "mantidos_editados": 0}
    for cod in codigos:
        campos = _campos_da_fonte(fonte[cod])
        campos.update(situacao="VIGENTE", revisado_em=agora.date().isoformat(),
                      proxima_revisao=(agora.date() + dt.timedelta(days=182)).isoformat())
        atual = con.execute("SELECT * FROM pops WHERE codigo = ?", (cod,)).fetchone()
        if atual is None:
            salvar(con, None, campos, quem, motivo, agora)
            s["criados"] += 1
        elif atual["atualizado_por"] not in AUTORES_CARGA:
            s["mantidos_editados"] += 1
        else:
            salvar(con, atual["id"], campos, quem, motivo, agora)
            s["atualizados"] += 1
    return s


def aplicar_reformatados(con: sqlite3.Connection, lista: Iterable[Dict], codigos: Iterable[str], quem: str,
                         motivo: str, agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """Troca o texto de POPs antigos pelo reformatado no modelo padrão, MANTENDO situação e datas de revisão.
    Não toca em POP editado pela tela (autor fora de AUTORES_CARGA)."""
    fonte = {p["codigo"]: p for p in lista}
    s = {"atualizados": 0, "mantidos_editados": 0, "ausentes": 0}
    for cod in codigos:
        atual = con.execute("SELECT * FROM pops WHERE codigo = ?", (cod,)).fetchone()
        if atual is None:
            s["ausentes"] += 1
        elif atual["atualizado_por"] not in AUTORES_CARGA:
            s["mantidos_editados"] += 1
        else:
            campos = _campos_da_fonte(fonte[cod])
            campos.update(situacao=atual["situacao"], revisado_em=atual["revisado_em"],
                          proxima_revisao=atual["proxima_revisao"])
            salvar(con, atual["id"], campos, quem, motivo, agora)
            s["atualizados"] += 1
    return s


def aplicar_complementos(con: sqlite3.Connection, complementos: Dict[str, Dict], quem: str, motivo: str,
                         agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """Preenche só os campos VAZIOS (pré-requisitos, atenção, conferência) dos POPs antigos. Mantém situação e datas.
    Não toca em POP editado pela tela (autor fora de AUTORES_CARGA)."""
    s = {"atualizados": 0, "mantidos_editados": 0, "sem_mudanca": 0, "ausentes": 0}
    for cod, extra in complementos.items():
        atual = con.execute("SELECT * FROM pops WHERE codigo = ?", (cod,)).fetchone()
        if atual is None:
            s["ausentes"] += 1
            continue
        if atual["atualizado_por"] not in AUTORES_CARGA:
            s["mantidos_editados"] += 1
            continue
        novos = {k: "\n".join(v) for k, v in extra.items() if not (atual[k] or "").strip()}
        if not novos:
            s["sem_mudanca"] += 1
            continue
        campos = {k: atual[k] for k in atual.keys() if k in CAMPOS_TEXTO or k in ("codigo", "titulo", "setor", "sistema",
                                                                                   "periodicidade", "situacao",
                                                                                   "revisado_em", "proxima_revisao")}
        campos.update(novos)
        salvar(con, atual["id"], campos, quem, motivo, agora)
        s["atualizados"] += 1
    return s


def ajustar_campos(con: sqlite3.Connection, ajustes: Dict[str, Dict], quem: str, motivo: str,
                   agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """Ajuste pontual de POPs já no banco: {codigo: {"retirar": {campo: [linhas]}, "trocar": {campo: valor}}}.
    Tira só as linhas exatas indicadas e troca só os campos indicados (ex.: situacao, telas); o resto fica como está.
    Não toca em POP editado pela tela (autor fora de AUTORES_CARGA)."""
    s = {"atualizados": 0, "mantidos_editados": 0, "sem_mudanca": 0, "ausentes": 0}
    for cod, aj in ajustes.items():
        atual = con.execute("SELECT * FROM pops WHERE codigo = ?", (cod,)).fetchone()
        if atual is None:
            s["ausentes"] += 1
            continue
        if atual["atualizado_por"] not in AUTORES_CARGA:
            s["mantidos_editados"] += 1
            continue
        campos = {k: atual[k] for k in CAMPOS}
        for k, linhas in aj.get("retirar", {}).items():
            campos[k] = "\n".join(l for l in (campos[k] or "").split("\n") if l not in linhas)
        campos.update(aj.get("trocar", {}))
        if all((campos[k] or "") == (atual[k] or "") for k in CAMPOS):
            s["sem_mudanca"] += 1
            continue
        salvar(con, atual["id"], campos, quem, motivo, agora)
        s["atualizados"] += 1
    return s


def carregar_iniciais(con: sqlite3.Connection, lista: Iterable[Dict], quem: str,
                      agora: Optional[dt.datetime] = None) -> Dict[str, int]:
    """Carga idempotente: inclui só os códigos que ainda não existem (nunca sobrescreve o que o Admin editou)."""
    novos = existentes = 0
    for p in lista:
        if con.execute("SELECT 1 FROM pops WHERE codigo = ?", (p["codigo"],)).fetchone():
            existentes += 1
            continue
        campos = dict(p)
        for k in CAMPOS_TEXTO:
            if isinstance(campos.get(k), (list, tuple)):
                campos[k] = "\n".join(campos[k]) if k != "telas" else ",".join(campos[k])
        campos.setdefault("situacao", "RASCUNHO")
        salvar(con, None, campos, quem, "carga inicial", agora)
        novos += 1
    return {"novos": novos, "existentes": existentes}
