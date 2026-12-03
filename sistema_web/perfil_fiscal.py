"""Obrigações pelo perfil da empresa (27/11/2026; usado pelo Fiscal, vale para qualquer setor).

Decisões do usuário (27/11/2026, sobre a planilha Quadro_Geral_Vencimentos_Sistema):
- Perfil da empresa: UF e município (relatório de Empresas do ERP) + características marcadas pelos coordenadores
  e pelo Admin (colaborador só vê): contribuinte do ICMS, do IPI, obrigada à EFD ICMS/IPI, ao Sintegra, benefício DIRBI.
- Modelo: regimes + locais (UF ou "UF/MUNICÍPIO"; exceções) + característica exigida + vigência por competência.
- Itens "quando houver" (condicionais) são sempre gerados; o responsável marca "não se aplica nesta competência",
  e a marca passa para a competência seguinte (pode desfazer).
- Vencimento legal: dia fixo, N-ésimo dia útil, último dia útil ou último dia do mês, N meses após a competência;
  manter/antecipar/postergar em dia não útil (feriados nacionais; estaduais e municipais conforme a esfera).
  Prazo interno da tarefa = vencimento legal menos a margem do modelo em dias úteis (Fiscal: 2).
- ⚠ da planilha = "a confirmar": aparece na tarefa até o coordenador confirmar no modelo. Prazo legal não é presumido:
  o que vale é o que a equipe cadastrou.
- Ajuste por empresa: Seguir o perfil / Sempre gerar / Nunca gerar (motivo obrigatório, histórico) e dia próprio.
"""
from __future__ import annotations

import calendar
import datetime as dt
import re
import sqlite3
from typing import Dict, Iterable, List, Optional, Tuple

from despesas_auto import util

from . import db

CARACTERISTICAS = {
    "ICMS": "Contribuinte do ICMS",
    "IPI": "Contribuinte do IPI",
    "EFD_ICMS_IPI": "Obrigada à EFD ICMS/IPI",
    "SINTEGRA": "Obrigada ao Sintegra",
    "DIRBI": "Usufrui benefício fiscal (DIRBI)",
}
TIPOS_PRAZO = {
    "DIA": "Dia fixo",
    "DIA_UTIL": "N-ésimo dia útil",
    "ULTIMO_DIA_UTIL": "Último dia útil",
    "ULTIMO_DIA": "Último dia do mês",
}
ESFERAS = {"FEDERAL": "Federal", "ESTADUAL": "Estadual", "MUNICIPAL": "Municipal"}
UFS = ("AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO").split()
MODOS = {"SEMPRE": "Sempre gerar", "NUNCA": "Nunca gerar"}
PAPEIS = {"TAREFA": "Gera tarefa própria", "ETAPA": "Etapa do fechamento do setor",
          "FECHAMENTO": "Fechamento da empresa (reúne as etapas do setor)"}


class ErroPerfil(ValueError):
    pass


# --------------------------------------------------------------------------------------------- locais
def norm_municipio(txt: Optional[str]) -> str:
    return " ".join(util.norm_txt(txt or "").upper().replace("-", " ").split())


def ler_locais(txt: Optional[str]) -> List[str]:
    """'MG, SP/São Paulo' -> ['MG', 'SP/SAO PAULO']."""
    saida = []
    for parte in re.split(r"[,;]", txt or ""):
        parte = parte.strip()
        if not parte:
            continue
        uf, _, mun = parte.partition("/")
        uf = uf.strip().upper()
        if uf not in UFS:
            raise ErroPerfil(f"Local inválido: {parte} (use a UF, como MG, ou UF/Município, como SP/São Paulo).")
        saida.append(f"{uf}/{norm_municipio(mun)}" if mun.strip() else uf)
    return saida


def _no_local(e, locais: Iterable[str]) -> bool:
    uf, mun = (e["uf"] or "").upper(), norm_municipio(e["municipio"])
    for loc in locais:
        luf, _, lmun = loc.partition("/")
        if luf == uf and (not lmun or lmun == mun):
            return True
    return False


def caracteristicas_de(e) -> set:
    return set(filter(None, (e["caracteristicas"] or "").split(",")))


# --------------------------------------------------------------------------------------------- quem recebe
def no_perfil(m, e, comp: str) -> bool:
    """A empresa se enquadra no modelo pelo perfil (sem olhar ajuste manual nem setor atendido)."""
    regimes = set(filter(None, (m["regimes"] or "").split(",")))
    if regimes and e["regime"] not in regimes:
        return False
    locais = ler_locais(m["locais"])
    if locais and not _no_local(e, locais):
        return False
    if _no_local(e, ler_locais(m["exceto_locais"])):
        return False
    if m["exige"] and m["exige"] not in caracteristicas_de(e):
        return False
    return True


def na_vigencia(m, comp: str) -> bool:
    return (not m["vigencia_inicio"] or comp >= m["vigencia_inicio"]) and (not m["vigencia_fim"] or comp <= m["vigencia_fim"])


def ajustes(con: sqlite3.Connection, empresa: Optional[str] = None) -> Dict[Tuple[str, int], sqlite3.Row]:
    sql, args = "SELECT * FROM empresa_obrigacoes", ()
    if empresa:
        sql, args = sql + " WHERE empresa = ?", (empresa,)
    return {(r["empresa"], r["modelo_id"]): r for r in con.execute(sql, args)}


def decidir(m, e, comp: str, ajuste=None) -> Tuple[bool, str]:
    """(gera?, motivo) — vigência e periodicidade já conferidas por quem chama."""
    if ajuste is not None:
        if ajuste["modo"] == "NUNCA":
            return False, "ajuste manual: nunca gerar"
        return True, "ajuste manual: sempre gerar"
    return (True, "perfil") if no_perfil(m, e, comp) else (False, "fora do perfil")


# --------------------------------------------------------------------------------------------- calendário
class Calendario:
    """Feriados por esfera: federal = nacionais; estadual = + da UF; municipal = + do município."""

    def __init__(self, con: sqlite3.Connection):
        self._linhas = con.execute("SELECT data, uf, municipio FROM feriados").fetchall()
        self._cache: Dict[tuple, set] = {}

    def para(self, esfera: str, uf: Optional[str], municipio: Optional[str]) -> set:
        uf = (uf or "").upper() if esfera in ("ESTADUAL", "MUNICIPAL") else ""
        mun = norm_municipio(municipio) if esfera == "MUNICIPAL" else ""
        chave = (uf, mun)
        if chave not in self._cache:
            self._cache[chave] = {r["data"] for r in self._linhas
                                  if not r["uf"] or (r["uf"] == uf and (not r["municipio"] or
                                                                        norm_municipio(r["municipio"]) == mun))}
        return self._cache[chave]


def dia_util(d: dt.date, fer: set) -> bool:
    return d.weekday() < 5 and d.isoformat() not in fer


def _somar_meses(comp: str, n: int) -> Tuple[int, int]:
    ano, mes = int(comp[:4]), int(comp[5:7]) + n
    ano += (mes - 1) // 12
    return ano, (mes - 1) % 12 + 1


def _mover(d: dt.date, passo: int, fer: set) -> dt.date:
    for _ in range(20):
        if dia_util(d, fer):
            break
        d += dt.timedelta(days=passo)
    return d


def vencimento(m, comp: str, fer: set, dia_proprio: Optional[int] = None) -> Optional[dt.date]:
    """Data legal da obrigação na competência (já ajustada para dia útil conforme o modelo)."""
    tipo = "DIA" if dia_proprio else (m["tipo_prazo"] or "DIA")
    n = dia_proprio or m["dia_prazo"]
    ano, mes = _somar_meses(comp, m["meses_apos"] or 0)
    ultimo = calendar.monthrange(ano, mes)[1]
    if tipo == "ULTIMO_DIA_UTIL":
        return _mover(dt.date(ano, mes, ultimo), -1, fer)
    if tipo == "DIA_UTIL":
        if not n:
            return None
        d, contados = dt.date(ano, mes, 1), 0
        while True:
            if dia_util(d, fer):
                contados += 1
                if contados == n:
                    return d
            d += dt.timedelta(days=1)
    if tipo == "ULTIMO_DIA":
        d = dt.date(ano, mes, ultimo)
    else:
        if not n:
            return None
        d = dt.date(ano, mes, min(n, ultimo))
    passo = {"ANTECIPAR": -1, "POSTERGAR": 1}.get(m["dia_nao_util"])
    return _mover(d, passo, fer) if passo else d


def menos_dias_uteis(d: dt.date, n: int, fer: set) -> dt.date:
    while n > 0:
        d -= dt.timedelta(days=1)
        if dia_util(d, fer):
            n -= 1
    return d


def datas(m, comp: str, fer: set, dia_proprio: Optional[int] = None) -> Tuple[Optional[str], Optional[str]]:
    """(vencimento legal, prazo interno) em AAAA-MM-DD."""
    v = vencimento(m, comp, fer, dia_proprio)
    if v is None:
        return None, None
    p = menos_dias_uteis(v, m["margem_dias"] or 0, fer)
    return v.isoformat(), p.isoformat()


def descrever_vencimento(m) -> str:
    tipo = m["tipo_prazo"] or "DIA"
    if tipo == "DIA" and not m["dia_prazo"]:
        return "sem prazo definido"
    quando = {0: "do mês da competência", 1: "do mês seguinte", 2: "do 2º mês seguinte"}.get(
        m["meses_apos"], f"do {m['meses_apos']}º mês seguinte")
    base = {"DIA": f"dia {m['dia_prazo']}", "DIA_UTIL": f"{m['dia_prazo']}º dia útil",
            "ULTIMO_DIA_UTIL": "último dia útil", "ULTIMO_DIA": "último dia"}[tipo]
    regra = "" if tipo in ("DIA_UTIL", "ULTIMO_DIA_UTIL") else {
        "MANTER": "", "ANTECIPAR": " (antecipa se não for dia útil)", "POSTERGAR": " (adia se não for dia útil)"}[m["dia_nao_util"]]
    margem = f"; prazo interno {m['margem_dias']} dia(s) útil(eis) antes" if m["margem_dias"] else ""
    return f"{base} {quando}{regra}{margem}"


# --------------------------------------------------------------------------------------------- perfil e ajustes
def salvar_perfil(con: sqlite3.Connection, cnpj: str, uf: str, municipio: str, marcadas: Iterable[str]) -> None:
    uf = (uf or "").strip().upper()
    if uf and uf not in UFS:
        raise ErroPerfil("UF inválida.")
    mun = " ".join((municipio or "").split()).upper()[:60]
    cars = [c for c in CARACTERISTICAS if c in set(marcadas)]
    con.execute("UPDATE empresas SET uf = ?, municipio = ?, caracteristicas = ?, atualizado_em = ? WHERE cnpj = ?",
                (uf or None, mun or None, ",".join(cars), db.agora_txt(), cnpj))


def salvar_ajuste(con: sqlite3.Connection, cnpj: str, mid: int, modo: str, motivo: str, dia_proprio, quem: str,
                  agora: Optional[dt.datetime] = None) -> None:
    agora_txt = db.agora_txt(agora)
    motivo = " ".join((motivo or "").split())[:300]
    dia = None
    if dia_proprio not in (None, ""):
        try:
            dia = int(dia_proprio)
        except (TypeError, ValueError):
            raise ErroPerfil("Dia próprio inválido.") from None
        if not 1 <= dia <= 31:
            raise ErroPerfil("Dia próprio deve ser de 1 a 31.")
    if modo == "PERFIL":
        if dia:
            raise ErroPerfil("Dia próprio só com 'Sempre gerar'.")
        con.execute("DELETE FROM empresa_obrigacoes WHERE empresa = ? AND modelo_id = ?", (cnpj, mid))
    else:
        if modo not in MODOS:
            raise ErroPerfil("Escolha seguir o perfil, sempre gerar ou nunca gerar.")
        if len(motivo) < 5:
            raise ErroPerfil("Informe o motivo do ajuste.")
        if modo == "NUNCA" and dia:
            raise ErroPerfil("Dia próprio não faz sentido com 'Nunca gerar'.")
        con.execute("INSERT INTO empresa_obrigacoes (empresa, modelo_id, modo, dia_proprio, motivo, por, em) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(empresa, modelo_id) DO UPDATE SET modo = excluded.modo, "
                    "dia_proprio = excluded.dia_proprio, motivo = excluded.motivo, por = excluded.por, em = excluded.em",
                    (cnpj, mid, modo, dia, motivo, quem, agora_txt))
    con.execute("INSERT INTO empresa_obrigacoes_hist (empresa, modelo_id, modo, dia_proprio, motivo, por, em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)", (cnpj, mid, modo, dia, motivo or None, quem, agora_txt))


def historico_ajustes(con: sqlite3.Connection, cnpj: str) -> list:
    return con.execute("SELECT h.*, m.nome FROM empresa_obrigacoes_hist h JOIN modelos_obrigacao m ON m.id = h.modelo_id "
                       "WHERE h.empresa = ? ORDER BY h.id DESC LIMIT 30", (cnpj,)).fetchall()


def quadro_empresa(con: sqlite3.Connection, e, departamento: str, comp: str) -> List[Dict]:
    """Ficha da empresa: cada obrigação do setor, se gera pelo perfil, o ajuste e a data da competência."""
    from . import carteira, tarefas
    cal = Calendario(con)
    ajs = ajustes(con, e["cnpj"])
    saida = []
    for m in carteira.modelos(con, departamento):
        if m["papel"] == "FECHAMENTO":
            continue
        aj = ajs.get((e["cnpj"], m["id"]))
        perfil = no_perfil(m, e, comp)
        gera, motivo = decidir(m, e, comp, aj)
        vig = na_vigencia(m, comp) and tarefas.aplica_na_competencia(m, comp)
        venc, prazo = datas(m, comp, cal.para(m["esfera"], e["uf"], e["municipio"]), aj["dia_proprio"] if aj else None)
        saida.append({"m": m, "ajuste": aj, "perfil": perfil, "gera": gera and bool(m["ativo"]), "motivo": motivo,
                      "na_competencia": vig, "vencimento": venc if vig else None, "prazo": prazo if vig else None})
    saida.sort(key=lambda x: (not x["gera"], not x["m"]["ativo"], x["m"]["nome"].lower()))
    return saida


def previa(con: sqlite3.Connection, departamento: str, comp: str, incluir_inativos: bool = True) -> Dict:
    """O que seria gerado na competência, sem gravar nada (inclui modelos inativos, para validar antes de ligar)."""
    from . import carteira, tarefas
    cal = Calendario(con)
    ajs = ajustes(con)
    campo = carteira.SETORES[departamento][0]
    empresas_l = con.execute(f"SELECT * FROM empresas WHERE ativa = 1 AND {campo} = 1 ORDER BY nome COLLATE NOCASE").fetchall()
    existentes = {(r["empresa"], r["modelo_id"]) for r in con.execute(
        "SELECT empresa, modelo_id FROM tarefas WHERE competencia = ?", (comp,))}
    modelos_l = [m for m in carteira.modelos(con, departamento) if incluir_inativos or m["ativo"]]
    por_modelo, linhas = [], []
    fechamentos = [m for m in modelos_l if m["papel"] == "FECHAMENTO"]
    for m in modelos_l:
        if m["papel"] == "FECHAMENTO":
            continue
        if not (na_vigencia(m, comp) and tarefas.aplica_na_competencia(m, comp)):
            por_modelo.append({"m": m, "qtd": 0, "fora": True})
            continue
        qtd = 0
        for e in empresas_l:
            aj = ajs.get((e["cnpj"], m["id"]))
            gera, motivo = decidir(m, e, comp, aj)
            if not gera:
                continue
            qtd += 1
            venc, prazo = datas(m, comp, cal.para(m["esfera"], e["uf"], e["municipio"]), aj["dia_proprio"] if aj else None)
            linhas.append({"empresa": e, "m": m, "vencimento": venc, "prazo": prazo, "motivo": motivo,
                           "ja_existe": (e["cnpj"], m["id"]) in existentes})
        por_modelo.append({"m": m, "qtd": qtd, "fora": False})
    com_etapa = {l["empresa"]["cnpj"] for l in linhas if l["m"]["papel"] == "ETAPA"}
    for m in fechamentos:
        por_modelo.insert(0, {"m": m, "qtd": len(com_etapa), "fora": False, "fechamento": True})
    sem_uf = [e for e in empresas_l if not e["uf"]]
    return {"competencia": comp, "por_modelo": por_modelo, "linhas": linhas, "empresas": len(empresas_l),
            "sem_uf": sem_uf}
