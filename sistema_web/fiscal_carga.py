"""Carga das obrigações do Fiscal (27/11/2026). Idempotente: não sobrescreve o que a equipe já editou.

Uso (no PC servidor):
    python -m sistema_web.fiscal_carga [--empresas Empresas.xls] [--modelos] [--feriados] [--dados pasta]

--empresas  relatório "Empresas" (dados cadastrais) do ERP: grava UF e município das empresas do sistema (pelo
            CNPJ/CPF; CNPJ com 2 cadastros pelo código) e, para quem ainda não tem características, sugere
            "Contribuinte do ICMS" (IE preenchida) e "Obrigada à EFD ICMS/IPI" (contribuinte do ICMS no Presumido/Real).
--modelos   cadastra as obrigações da planilha Quadro_Geral_Vencimentos_Sistema (aba Vencimentos) como INATIVAS,
            para conferir na prévia antes de ligar; obrigação com o mesmo nome no Fiscal não é alterada.
--fechamento  1 tarefa "Fechamento Fiscal" por empresa com as obrigações como etapas (arquiva as tarefas por
              obrigação, gera a competência em trabalho) e liga o "Como fazer" das etapas aos POPs.
--feriados  feriados nacionais (lei) de 2026 a 2028, Sexta-feira Santa, Carnaval e Corpus Christi (pontos
            facultativos, marcados "conferir"), 09/07 em SP e 25/01 em São Paulo (capital).
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import re
from pathlib import Path
from typing import Dict, List

from . import auth, carteira, db, perfil_fiscal

TODOS = "SIMPLES,PRESUMIDO,REAL"
LPLR = "PRESUMIDO,REAL"
SN = "SIMPLES"

# Uma linha da planilha = uma obrigação (decisões de 27/11/2026: linhas que juntam tributos = uma tarefa só;
# MIT junto da DCTFWeb; toda data com prazo interno 2 dias úteis antes; revisão opcional; "quando houver" = gera sempre
# e o responsável marca "não se aplica"; ⚠ = a confirmar). Regras de dia não útil e vencimentos: como na planilha.
MODELOS: List[Dict] = [
    dict(nome="DCTFWeb e MIT", regimes=LPLR, tipo_prazo="ULTIMO_DIA_UTIL", condicional=1,
         nota="MIT dentro da DCTFWeb. Planilha: conforme obrigatoriedade."),
    dict(nome="DCTFWeb", regimes=SN, tipo_prazo="ULTIMO_DIA_UTIL", condicional=1,
         nota="Planilha: conforme obrigatoriedade."),
    dict(nome="EFD-Reinf", regimes=TODOS, dia_prazo=15, dia_nao_util="ANTECIPAR", condicional=1,
         nota="Quem tiver fato a informar."),
    dict(nome="DIRBI", regimes=TODOS, dia_prazo=30, dia_nao_util="ANTECIPAR", exige="DIRBI", a_confirmar=1,
         nota="Quem usufrui benefício listado. Planilha: antecipar por segurança ⚠."),
    dict(nome="INSS, IRRF, CSRF", regimes=TODOS, dia_prazo=20, dia_nao_util="ANTECIPAR", condicional=1,
         nota="Quando houver. Uma tarefa: lançamento das guias."),
    dict(nome="FGTS Digital", regimes=TODOS, dia_prazo=20, dia_nao_util="ANTECIPAR", condicional=1,
         nota="Com empregados."),
    dict(nome="PGDAS-D e DAS", regimes=SN, dia_prazo=20, dia_nao_util="POSTERGAR", libera_setores=1),
    dict(nome="PIS e Cofins", regimes=LPLR, dia_prazo=25, dia_nao_util="ANTECIPAR", vigencia_fim="2026-12",
         libera_setores=1, nota="Somente até a competência 12/2026 (depois CBS).", retificacao="PIS_COFINS"),
    dict(nome="CBS", regimes=LPLR, tipo_prazo="ULTIMO_DIA_UTIL", vigencia_inicio="2027-01", libera_setores=1,
         nota="A partir da competência 01/2027."),
    dict(nome="IPI", regimes=TODOS, dia_prazo=25, dia_nao_util="ANTECIPAR", exige="IPI",
         nota="Regra geral. Contribuintes do IPI."),
    dict(nome="IRPJ e CSLL", regimes=LPLR, tipo_prazo="ULTIMO_DIA_UTIL", condicional=1,
         nota="Estimativa ou quotas."),
    dict(nome="EFD-Contribuições", regimes=LPLR, tipo_prazo="DIA_UTIL", dia_prazo=5, meses_apos=2,
         vigencia_fim="2026-12", nota="Até 12/2026; depois só transição (a definir).", retificacao="PIS_COFINS"),
    dict(nome="ICMS (MG)", regimes=LPLR, dia_prazo=8, dia_nao_util="ANTECIPAR", esfera="ESTADUAL", locais="MG",
         exige="ICMS", nota="Comércio, indústria (geral) e transporte.", retificacao="ICMS"),
    dict(nome="ICMS-ST/DIFAL na DeSTDA (MG)", regimes=SN, dia_prazo=2, meses_apos=2, dia_nao_util="POSTERGAR",
         esfera="ESTADUAL", locais="MG", exige="ICMS", condicional=1, a_confirmar=1),
    dict(nome="EFD ICMS/IPI (MG)", regimes=TODOS, dia_prazo=15, dia_nao_util="ANTECIPAR", esfera="ESTADUAL",
         locais="MG", exige="EFD_ICMS_IPI", a_confirmar=1, nota="Obrigados. Planilha: antecipar por segurança ⚠.",
         retificacao="ICMS"),
    dict(nome="Sintegra (MG)", regimes=TODOS, dia_prazo=15, dia_nao_util="ANTECIPAR", esfera="ESTADUAL",
         locais="MG", exige="SINTEGRA", a_confirmar=1, nota="Planilha: antecipar por segurança ⚠."),
    dict(nome="ICMS CPR 1200 (SP)", regimes=LPLR, dia_prazo=20, dia_nao_util="POSTERGAR", esfera="ESTADUAL",
         locais="SP", exige="ICMS", nota="Maioria.", retificacao="ICMS"),
    dict(nome="EFD ICMS/IPI (SP)", regimes=TODOS, dia_prazo=20, dia_nao_util="ANTECIPAR", esfera="ESTADUAL",
         locais="SP", exige="EFD_ICMS_IPI", a_confirmar=1, nota="Obrigados. Planilha: antecipar por segurança ⚠.",
         retificacao="ICMS"),
    dict(nome="DIFAL/antecipação (SP)", regimes=SN, tipo_prazo="ULTIMO_DIA", meses_apos=2, dia_nao_util="POSTERGAR",
         esfera="ESTADUAL", locais="SP", exige="ICMS", condicional=1, a_confirmar=1),
    dict(nome="DeSTDA", regimes=SN, dia_prazo=28, dia_nao_util="POSTERGAR", esfera="ESTADUAL", locais="MG,SP",
         exige="ICMS", nota="Simples contribuinte do ICMS."),
    dict(nome="ISSQN", regimes=TODOS, dia_prazo=10, dia_nao_util="ANTECIPAR", esfera="MUNICIPAL",
         exceto_locais="SP/SAO PAULO", condicional=1, nota="Presumido/Real; Simples nas retenções."),
    dict(nome="ISS (São Paulo capital)", regimes=TODOS, dia_prazo=10, dia_nao_util="POSTERGAR", esfera="MUNICIPAL",
         locais="SP/SAO PAULO", condicional=1, a_confirmar=1, nota="Presumido/Real; Simples nas retenções."),
    dict(nome="Informações anuais do Simples (antiga Defis)", regimes=SN, periodicidade="ANUAL", mes_anual=12,
         dia_prazo=31, meses_apos=3, dia_nao_util="ANTECIPAR", a_confirmar=1,
         nota="31 de março do ano seguinte. Planilha: confirmar ⚠."),
]
PADRAO = dict(periodicidade="MENSAL", mes_anual=None, dia_prazo=None, meses_apos=1, dia_nao_util="MANTER",
              tipo_prazo="DIA", esfera="FEDERAL", locais="", exceto_locais="", exige="", vigencia_inicio=None,
              vigencia_fim=None, margem_dias=2, condicional=0, a_confirmar=0, nota=None, libera_setores=0,
              aguarda_fiscal=0, revisao_opcional=1, papel="ETAPA", retificacao=None)


# Fechamento Fiscal (27/11/2026, pedido do usuário): 1 tarefa por empresa e competência; as obrigações acima viram
# ETAPAS dessa tarefa (cada uma com prazo interno e vencimento legal, em ordem de vencimento). Cada obrigação é UMA
# etapa (Concluir = obrigação entregue); o passo a passo fica no "Como fazer" (POPs do Manual Fiscal 3.1, minuta).
FECHAMENTO = "Fechamento Fiscal"
# "Como fazer" na etapa: POP (código) -> nomes de etapa (pops.etapas)
POPS_ETAPAS: Dict[str, List[str]] = {
    "POP-FIS-001": ["DCTFWeb e MIT", "DCTFWeb", "EFD-Reinf", "DIRBI", "INSS, IRRF, CSRF", "FGTS Digital", "PIS e Cofins",
                    "CBS", "IPI", "IRPJ e CSLL", "Sintegra (MG)"],
    "POP-FED-001": ["PGDAS-D e DAS", "Informações anuais do Simples (antiga Defis)"],
    "DOM-FIS-006": ["EFD-Contribuições"],
    "POP-EST-001": ["ICMS (MG)", "EFD ICMS/IPI (MG)"],
    "POP-EST-002": ["ICMS CPR 1200 (SP)", "EFD ICMS/IPI (SP)"],
    "DOM-FIS-005": ["ICMS-ST/DIFAL na DeSTDA (MG)", "DIFAL/antecipação (SP)", "DeSTDA"],
    "POP-MUN-001": ["ISSQN", "ISS (São Paulo capital)"],
}


def ligar_pops(con, quem: str) -> int:
    """Acrescenta os nomes das etapas no campo 'Etapas' dos POPs (nova versão no histórico; não apaga o que já há)."""
    from . import pops
    n = 0
    for codigo, nomes in POPS_ETAPAS.items():
        p_ = con.execute("SELECT * FROM pops WHERE codigo = ?", (codigo,)).fetchone()
        if p_ is None:
            continue
        atuais = [x for x in (p_["etapas"] or "").splitlines() if x.strip()]
        novos = [x for x in nomes if x not in atuais]
        if not novos:
            continue
        campos = {k: p_[k] for k in pops.CAMPOS}
        campos["etapas"] = "\n".join(atuais + novos)
        pops.salvar(con, p_["id"], campos, quem, "Ligação com as etapas do Fechamento Fiscal (Como fazer)")
        n += 1
    return n


def converter_fechamento(con, quem: str, hoje: dt.date) -> Dict:
    """Passa o Fiscal para 1 tarefa por empresa: cria o 'Fechamento Fiscal', torna as obrigações etapas, arquiva as
    tarefas por obrigação ainda não arquivadas (histórico preservado), gera a competência em trabalho e leva para as
    etapas o que já tinha sido concluído. Idempotente."""
    from . import fechamento, tarefas
    agora_txt = db.agora_txt()
    s = {"fechamento_criado": 0, "etapas": 0, "arquivadas": 0, "criadas": 0, "levadas": 0}
    concluidas: list = []
    con.execute("BEGIN IMMEDIATE")
    try:
        if not con.execute("SELECT 1 FROM modelos_obrigacao WHERE departamento = 'FISCAL' AND nome = ?",
                           (FECHAMENTO,)).fetchone():
            con.execute("INSERT INTO modelos_obrigacao (departamento, nome, regimes, periodicidade, meses_apos, papel, "
                        "revisao_opcional, ativo, criado_em, criado_por, nota) VALUES ('FISCAL', ?, '', 'MENSAL', 1, "
                        "'FECHAMENTO', 1, 1, ?, ?, ?)",
                        (FECHAMENTO, agora_txt, quem, "Obrigações da empresa na competência, em ordem de vencimento."))
            s["fechamento_criado"] = 1
        nomes = [m["nome"] for m in MODELOS]
        marc = ",".join("?" * len(nomes))
        ids = [r["id"] for r in con.execute(f"SELECT id FROM modelos_obrigacao WHERE departamento = 'FISCAL' AND nome IN "
                                            f"({marc})", nomes)]
        if ids:
            im = ",".join("?" * len(ids))
            s["etapas"] = con.execute(f"UPDATE modelos_obrigacao SET papel = 'ETAPA', atualizado_em = ?, atualizado_por = ? "
                                      f"WHERE id IN ({im}) AND papel <> 'ETAPA'", (agora_txt, quem, *ids)).rowcount
            con.execute(f"DELETE FROM modelo_etapas WHERE modelo_id IN ({im})", ids)   # passos viram o "Como fazer"
            antigas = con.execute(f"SELECT * FROM tarefas WHERE modelo_id IN ({im}) AND arquivada_em IS NULL", ids).fetchall()
            concluidas = [t for t in antigas if t["status"] == "CONCLUIDA"]
            for t in antigas:
                con.execute("UPDATE tarefas SET status = 'CONCLUIDA', arquivada_em = ?, atualizado_em = ?, atualizado_por = ? "
                            "WHERE id = ?", (agora_txt, agora_txt, quem, t["id"]))
                con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES (?, ?, ?, "
                            "'ARQUIVADA', ?)", (t["id"], agora_txt, quem,
                                                f"substituída pela etapa do {FECHAMENTO} (situação era {t['status']})"))
            s["arquivadas"] = len(antigas)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    r = tarefas.gerar(con, tarefas.competencia_em_trabalho(con, hoje), quem)
    s["criadas"] = r["criadas"]
    fech = con.execute("SELECT id FROM modelos_obrigacao WHERE departamento = 'FISCAL' AND nome = ?", (FECHAMENTO,)).fetchone()
    for t in concluidas:
        alvo = con.execute("SELECT te.id, te.tarefa_id FROM tarefa_etapas te JOIN tarefas f ON f.id = te.tarefa_id WHERE "
                           "f.empresa = ? AND f.competencia = ? AND f.modelo_id = ? AND te.modelo_id = ? AND "
                           "te.situacao = 'PENDENTE'", (t["empresa"], t["competencia"], fech["id"], t["modelo_id"])).fetchone()
        if alvo is None:
            continue
        nao = bool(t["nao_se_aplica"])
        con.execute("UPDATE tarefa_etapas SET situacao = ?, por = ?, em = ?, obs = ? WHERE id = ?",
                    ("NAO_SE_APLICA" if nao else "CONCLUIDA", t["atualizado_por"] or quem, t["concluida_em"] or agora_txt,
                     "da tarefa anterior (por obrigação)", alvo["id"]))
        con.execute("UPDATE tarefas SET status = 'ANDAMENTO' WHERE id = ? AND status = 'PENDENTE'", (alvo["tarefa_id"],))
        fechamento.recalcular_prazo(con, alvo["tarefa_id"])
        s["levadas"] += 1
    return s


def carregar_modelos(con, quem: str, agora_txt: str) -> int:
    novos = 0
    for m in MODELOS:
        d = dict(PADRAO, **m)
        if con.execute("SELECT 1 FROM modelos_obrigacao WHERE departamento = 'FISCAL' AND nome = ?",
                       (d["nome"],)).fetchone():
            continue
        d.update(departamento="FISCAL", ativo=0, criado_em=agora_txt, criado_por=quem)
        con.execute(f"INSERT INTO modelos_obrigacao ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                    tuple(d.values()))
        novos += 1
    return novos


# --------------------------------------------------------------------------------------------- feriados
def _pascoa(ano: int) -> dt.date:
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    mes = (h + l_ - 7 * m + 114) // 31
    dia = (h + l_ - 7 * m + 114) % 31 + 1
    return dt.date(ano, mes, dia)


def feriados_padrao(anos) -> List[tuple]:
    """(data, descrição, uf, município)."""
    fixos = [("01-01", "Confraternização Universal"), ("04-21", "Tiradentes"), ("05-01", "Dia do Trabalho"),
             ("09-07", "Independência do Brasil"), ("10-12", "Nossa Senhora Aparecida"), ("11-02", "Finados"),
             ("11-15", "Proclamação da República"), ("11-20", "Dia Nacional de Zumbi e da Consciência Negra"),
             ("12-25", "Natal")]
    saida = []
    for ano in anos:
        saida += [(f"{ano}-{md}", desc, "", "") for md, desc in fixos]
        p = _pascoa(ano)
        saida += [((p - dt.timedelta(days=48)).isoformat(), "Carnaval (ponto facultativo – conferir)", "", ""),
                  ((p - dt.timedelta(days=47)).isoformat(), "Carnaval (ponto facultativo – conferir)", "", ""),
                  ((p - dt.timedelta(days=2)).isoformat(), "Sexta-feira Santa (conferir)", "", ""),
                  ((p + dt.timedelta(days=60)).isoformat(), "Corpus Christi (ponto facultativo – conferir)", "", ""),
                  (f"{ano}-07-09", "Revolução Constitucionalista (SP)", "SP", ""),
                  (f"{ano}-01-25", "Aniversário de São Paulo", "SP", "SAO PAULO")]
    return saida


def carregar_feriados(con, anos=(2026, 2027, 2028)) -> int:
    n = 0
    for data, desc, uf, mun in feriados_padrao(anos):
        n += con.execute("INSERT OR IGNORE INTO feriados (data, descricao, uf, municipio) VALUES (?, ?, ?, ?)",
                         (data, desc, uf, mun)).rowcount
    return n


# --------------------------------------------------------------------------------------------- empresas (UF)
def ler_dados_cadastrais(conteudo: bytes) -> List[Dict]:
    """Relatório 'Empresas' (DADOS CADASTRAIS) do ERP: um bloco por empresa, campos 'Rótulo:' valor."""
    from python_calamine import CalamineWorkbook
    wb = CalamineWorkbook.from_filelike(io.BytesIO(conteudo))
    linhas = wb.get_sheet_by_name(wb.sheet_names[0]).to_python()
    blocos, atual = [], None
    for r in linhas:
        cel = [str(c).strip() if c is not None else "" for c in r]
        for i, c in enumerate(cel):
            if not c.endswith(":"):
                continue
            val = next((x for x in cel[i + 1:] if x), "")
            val = "" if val.endswith(":") else val
            if c == "Código:":
                atual = {}
                blocos.append(atual)
            if atual is not None and c not in atual:
                atual[c] = val
    if not blocos:
        raise ValueError("Não é o relatório 'Empresas' (dados cadastrais) do ERP.")
    return [{"codigo": b.get("Código:", ""), "documento": re.sub(r"\D", "", b.get("CNPJ/CPF/CEI/CAEPF:", "")),
             "uf": b.get("UF:", "").upper(), "municipio": b.get("Município:", "").upper()} for b in blocos]


def carregar_empresas(con, conteudo: bytes) -> Dict:
    fichas = ler_dados_cadastrais(conteudo)
    s = {"lidas": len(fichas), "com_uf": 0, "sem_correspondencia": 0, "caracteristicas": 0}
    for e in con.execute("SELECT * FROM empresas").fetchall():
        doc = carteira.doc_real(e["cnpj"])
        cands = [f for f in fichas if f["documento"] == doc]
        if len(cands) > 1:
            cands = [f for f in cands if str(f["codigo"]) == str(e["codigo"])] or cands
        if not cands:
            s["sem_correspondencia"] += 1
            continue
        f = cands[0]
        if f["uf"] in perfil_fiscal.UFS:
            con.execute("UPDATE empresas SET uf = ?, municipio = ? WHERE cnpj = ?", (f["uf"], f["municipio"] or None,
                                                                                    e["cnpj"]))
            s["com_uf"] += 1
        if not e["caracteristicas"]:
            ie = re.sub(r"\D", "", e["ie"] or "")
            cars = []
            if ie:
                cars.append("ICMS")
                if e["regime"] in ("PRESUMIDO", "REAL"):
                    cars.append("EFD_ICMS_IPI")
            if cars:
                con.execute("UPDATE empresas SET caracteristicas = ? WHERE cnpj = ?", (",".join(cars), e["cnpj"]))
                s["caracteristicas"] += 1
    return s


def main(argv=None) -> int:
    from .app import PASTA_APP
    ap = argparse.ArgumentParser(description="Carga das obrigações do Fiscal")
    ap.add_argument("--empresas")
    ap.add_argument("--modelos", action="store_true")
    ap.add_argument("--feriados", action="store_true")
    ap.add_argument("--fechamento", action="store_true")
    ap.add_argument("--dados", default=str(PASTA_APP / "dados_sistema"))
    a = ap.parse_args(argv)
    caminho = Path(a.dados) / "sistema.db"
    db.inicializar(caminho, PASTA_APP / "base")
    con = db.conectar(caminho)

    def registrar(det: str) -> None:
        auth.registrar(con, auth.OBRIGACAO, "Sistema (carga)", "127.0.0.1", det, departamento="FISCAL")
        print(det)
    try:
        agora_txt = db.agora_txt()
        if a.empresas:
            s = carregar_empresas(con, Path(a.empresas).read_bytes())
            registrar(f"Perfil fiscal pelo relatório de Empresas do ERP: {s['lidas']} lidas, {s['com_uf']} empresas "
                      f"com UF/município, {s['caracteristicas']} com características sugeridas, "
                      f"{s['sem_correspondencia']} sem correspondência")
        if a.modelos:
            registrar(f"Obrigações do Fiscal (planilha de vencimentos): {carregar_modelos(con, 'Sistema (carga)', agora_txt)} "
                      f"cadastradas como inativas")
        if a.feriados:
            registrar(f"Feriados: {carregar_feriados(con)} cadastrados")
        if a.fechamento:
            r = converter_fechamento(con, "Sistema (carga)", dt.date.today())
            registrar(f"{FECHAMENTO}: {r['etapas']} obrigações viraram etapas, {r['arquivadas']} tarefas por obrigação "
                      f"arquivadas, {r['criadas']} fechamentos criados, {r['levadas']} conclusões levadas para as etapas")
            registrar(f"POPs ligados às etapas (Como fazer): {ligar_pops(con, 'Sistema (carga)')}")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
