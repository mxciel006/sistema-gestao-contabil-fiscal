"""Motor de regras: aprendizado a partir de fontes validadas, definição de DÉBITO/CRÉDITO e auditoria.

Regras de negócio (derivadas da engenharia reversa da Despesas9 x Lançamentos 09/2026):
  * Cada linha da Despesas é uma PARCELA (rateio por natureza/centro de custo) e vira 1 lançamento:
        Data = Data emissão | Valor = Valor parcela | D = conta da despesa | C = conta do fornecedor
  * DÉBITO  <- Natureza do ERP (+ fornecedor quando a natureza é ambígua)
  * CRÉDITO <- conta reduzida do fornecedor (grupo FORNECEDORES do plano), exceto bancos marcados
              como "crédito direto" (ex.: cartão benefício, cujas despesas são creditadas na própria conta)
  * NF já escriturada no Fiscal (Entradas) gera lançamento pela integração fiscal -> a parcela da
    Despesas duplicaria a despesa e o fornecedor; por isso é segregada (opção configurável)
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import util
from .base_conhecimento import BaseConhecimento, Resolucao, chave_natureza
from .leitores import ArquivoDespesas, Lancamento, NotaEntrada

TOL = util.TOLERANCIA_ARREDONDAMENTO

# Motivos de segregação, em ordem de prioridade
M_OUTRA_EMPRESA = "OUTRA EMPRESA"
M_FORA_PERIODO = "FORA DA COMPETÊNCIA"
M_ID_DUPLICADO = "ID DUPLICADO NO(S) ARQUIVO(S)"
M_INCOMPLETO = "DADOS OBRIGATÓRIOS AUSENTES"
M_JA_LANCADO = "JÁ LANÇADO NA CONTABILIDADE"
M_FISCAL = "NF ESCRITURADA NO FISCAL (ENTRADAS)"
M_PENDENTE = "SEM CONTA DEFINIDA (PENDENTE)"
PRIORIDADE = [M_OUTRA_EMPRESA, M_FORA_PERIODO, M_ID_DUPLICADO, M_INCOMPLETO, M_JA_LANCADO, M_FISCAL, M_PENDENTE]


@dataclass
class Opcoes:
    segregar_fiscal: bool = True          # NF que está nas Entradas não vai para a importação
    segregar_lancados: bool = True        # parcela já existente nos Lançamentos não vai para a importação
    manter_preenchidos: bool = True       # DÉBITO/CRÉDITO já digitados na planilha são preservados
    credito_banco_sem_fornecedor: bool = True  # sem conta de fornecedor -> credita banco (status REVISAR)


@dataclass
class LinhaDespesa:
    arquivo: str
    linha_arquivo: int
    origem: ArquivoDespesas
    valores: List
    id: str = ""
    numero: str = ""
    nf_num: str = ""
    valor: Optional[float] = None
    valor_bruto: Optional[float] = None
    valor_total: Optional[float] = None
    valor_pago: Optional[float] = None
    razao: str = ""
    apelido: str = ""
    cnpj: str = ""
    cnpj_alerta: str = ""
    emissao: Optional[dt.date] = None
    data_debito: Optional[dt.date] = None
    natureza: str = ""
    banco: str = ""
    competencia_erp: str = ""
    cnpj_empresa: str = ""
    deb_orig: Optional[int] = None
    cred_orig: Optional[int] = None
    # resultado
    debito: Optional[int] = None
    credito: Optional[int] = None
    origem_debito: str = ""
    origem_credito: str = ""
    conf_debito: str = ""
    conf_credito: str = ""
    status: str = ""
    destino: str = ""
    motivos: List[str] = field(default_factory=list)
    alertas: List[str] = field(default_factory=list)
    revisar_debito: bool = False
    revisar_credito: bool = False
    fiscal: str = ""
    lancamento: str = ""

    @property
    def competencia(self) -> str:
        return util.competencia(self.emissao)

    @property
    def motivo_principal(self) -> str:
        for m in PRIORIDADE:
            if m in self.motivos:
                return m
        return ""

    @property
    def descricao_curta(self) -> str:
        return f"Id {self.id or '-'} | {self.numero} | {self.razao[:40]}"


# ============================================================================================
# Extração das linhas
# ============================================================================================
def _get(arq: ArquivoDespesas, valores: list, chave: str):
    i = arq.idx(chave)
    return valores[i] if i is not None and i < len(valores) else None


def _txt(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def extrair_linhas(arq: ArquivoDespesas) -> List[LinhaDespesa]:
    out = []
    for n, vals in enumerate(arq.linhas):
        g = lambda k: _get(arq, vals, k)  # noqa: E731
        doc, _tipo, alerta = util.norm_documento(g("CNPJ CPF FORNECEDOR"))
        ln = LinhaDespesa(
            arquivo=arq.arquivo.name, linha_arquivo=arq.linha_inicial + n, origem=arq, valores=vals,
            id=_txt(g("ID")), numero=_txt(g("NUMERO")), valor=util.to_float(g("VALOR PARCELA")),
            valor_bruto=util.to_float(g("VALOR BRUTO")), valor_total=util.to_float(g("VALOR TOTAL")),
            valor_pago=util.to_float(g("VALOR PAGO")), razao=_txt(g("RAZAO SOCIAL FORNECEDOR")),
            apelido=_txt(g("FORNECEDOR APELIDO")), cnpj=doc, cnpj_alerta=alerta,
            emissao=util.to_date(g("DATA EMISSAO")), data_debito=util.to_date(g("DATA DEBITO")) or
            util.to_date(g("DATA BAIXA")), natureza=_txt(g("NATUREZA")), banco=_txt(g("BANCO")),
            competencia_erp=_txt(g("COMPETENCIA")),
            cnpj_empresa=util.norm_documento(g("CNPJ EMPRESA RECEBIMENTO NF"))[0],
            deb_orig=util.codigo_conta(g("DEBITO")), cred_orig=util.codigo_conta(g("CREDITO")))
        ln.nf_num = util.numero_nf(g("NF")) or util.numero_nf(ln.numero)
        if ln.valor is not None:
            ln.valor = round(ln.valor, 2)
        out.append(ln)
    return out


def eh_linha_processavel(ln: LinhaDespesa) -> bool:
    """Linha do ERP apta a virar lançamento (tem natureza, valor e data de emissão)."""
    return bool(ln.natureza) and ln.valor is not None and ln.emissao is not None


def _id_linha(ln: LinhaDespesa) -> str:
    if ln.id:
        return ln.id
    return f"{ln.cnpj or util.nucleo_razao(ln.razao)}|{ln.numero}|{ln.valor}|{ln.emissao}"


# ============================================================================================
# Aprendizado
# ============================================================================================
def aprender_de_despesas(base: BaseConhecimento, linhas: List[LinhaDespesa]) -> int:
    """Valores digitados pelo usuário na planilha (DÉBITO/CRÉDITO) são conhecimento validado."""
    n = 0
    for ln in linhas:
        idl = _id_linha(ln)
        if ln.deb_orig and ln.natureza:
            base.aprender("NAT", f"NAT|DESP|{idl}", chave_natureza(ln.natureza), ln.cnpj, ln.natureza,
                          ln.deb_orig, "PLANILHA VALIDADA", ln.emissao, ln.arquivo)
            n += 1
        if ln.cred_orig and (ln.cnpj or ln.razao):
            base.aprender("FORN", f"FORN|DESP|{idl}", ln.cnpj or "NOME:" + util.nucleo_razao(ln.razao), ln.cnpj,
                          ln.razao, ln.cred_orig, "PLANILHA VALIDADA", ln.emissao, ln.arquivo)
            n += 1
    return n


_RE_REF = re.compile(r"^REFERENTE A (.+?) NF\s*(\S.*)$")
_RE_NF_FISCAL = re.compile(r"NF\. N[º°O]\s*(\d+)\s*-\s*(.+?)(?:\s+CONFORME|$)")


def _compacto(s: str) -> str:
    return re.sub(r"\s+", "", util.sem_acentos(str(s)).upper())


def _contem_nf(hist: str, ln: LinhaDespesa) -> bool:
    h = _compacto(hist)
    num = _compacto(ln.numero)
    return bool(num) and ("NF" + num) in h


def registrar_contas_extra(base: BaseConhecimento, lancs: List[Lancamento]) -> int:
    antes = len(base.extra)
    for l in lancs:
        m = _RE_REF.match(l.historico.strip())
        if m and l.debito and l.debito not in base.plano:
            base.registrar_conta_extra(l.debito, m.group(1).strip(), "HISTÓRICO DOS LANÇAMENTOS")
        for cod in (l.debito, l.credito):
            if cod and cod not in base.plano:
                base.registrar_conta_extra(cod, "", "LANÇAMENTOS")
        if l.debito and l.debito not in base.plano and l.historico.startswith("REFERENTE A ") and "NF" not in l.historico:
            nome = re.sub(r"\s+\S*\d\S*$", "", l.historico[12:]).strip()
            base.registrar_conta_extra(l.debito, nome, "HISTÓRICO DE PAGAMENTO")
    return len(base.extra) - antes


def vincular_provisoes(linhas: List[LinhaDespesa], lancs: List[Lancamento], usar_debito: str = "orig"
                       ) -> Dict[int, Tuple[Lancamento, str]]:
    """Liga cada parcela da Despesas ao lançamento de provisão já existente (1 para 1).

    usar_debito='orig' usa o DÉBITO digitado (aprendizado); 'final' usa o DÉBITO/CRÉDITO definidos
    pelo motor (verificação de duplicidade). Retorna {indice_linha: (lancamento, tipo_vinculo)}.
    """
    por_data: Dict[dt.date, List[Lancamento]] = defaultdict(list)
    for l in lancs:
        por_data[l.data].append(l)
    usados: set = set()
    res: Dict[int, Tuple[Lancamento, str]] = {}

    def deb(ln):
        return ln.deb_orig if usar_debito == "orig" else ln.debito

    def cred(ln):
        return None if usar_debito == "orig" else ln.credito

    # 1) vínculo exato: data + valor (+ NF no histórico ou mesmo débito) (+ mesmo crédito na verificação)
    for passo in ("nf", "conta"):
        for i, ln in enumerate(linhas):
            if i in res or ln.emissao is None or ln.valor is None:
                continue
            # data da provisão = emissão; despesas sem fornecedor (crédito direto no banco) podem ter sido
            # contabilizadas na data do pagamento
            datas = [ln.emissao] + ([ln.data_debito] if ln.data_debito and ln.data_debito != ln.emissao else [])
            cands = [l for d in datas for l in por_data.get(d, []) if id(l) not in usados
                     and abs(l.valor - ln.valor) <= TOL and l.debito and l.credito]
            if cred(ln):
                cands = [l for l in cands if l.credito == cred(ln) and l.debito == deb(ln)]
            if passo == "nf":
                cands = [l for l in cands if _contem_nf(l.historico, ln) and (not deb(ln) or l.debito == deb(ln))]
            else:
                cands = [l for l in cands if deb(ln) and l.debito == deb(ln) and l.historico.startswith("REFERENTE A")]
            if cands:
                cands.sort(key=lambda l: abs(l.valor - ln.valor))
                usados.add(id(cands[0]))
                tipo = "exato" if abs(cands[0].valor - ln.valor) < 0.005 else "arredondamento"
                res[i] = (cands[0], tipo)
    # 2) vínculo agrupado: várias parcelas da mesma NF lançadas num único valor
    grupos: Dict[tuple, List[int]] = defaultdict(list)
    for i, ln in enumerate(linhas):
        if i not in res and ln.emissao and ln.valor is not None:
            grupos[(ln.emissao, ln.cnpj, ln.numero, deb(ln))].append(i)
    for (data, _c, _n, d), idxs in grupos.items():
        if len(idxs) < 2:
            continue
        soma = round(sum(linhas[i].valor for i in idxs), 2)
        for l in por_data.get(data, []):
            if id(l) in usados or abs(l.valor - soma) > TOL or not _contem_nf(l.historico, linhas[idxs[0]]):
                continue
            if d and l.debito != d:
                continue
            if cred(linhas[idxs[0]]) and l.credito != cred(linhas[idxs[0]]):
                continue
            usados.add(id(l))
            for i in idxs:
                res[i] = (l, f"agrupado ({len(idxs)} parcelas = {soma:.2f})")
            break
    return res


def aprender_de_lancamentos(base: BaseConhecimento, linhas: List[LinhaDespesa], lancs: List[Lancamento],
                            notas: List[NotaEntrada], arquivo: str, fontes: Tuple[str, ...] = ("PROVISAO", "FISCAL", "PAGAMENTO")
                            ) -> Dict[str, int]:
    cont = Counter()
    # (a) provisões lançadas a partir da Despesas -> CNPJ->CRÉDITO e Natureza->DÉBITO
    if "PROVISAO" in fontes and linhas:
        for i, (l, _tipo) in vincular_provisoes(linhas, lancs, "orig").items():
            ln = linhas[i]
            idl = _id_linha(ln)
            if ln.cnpj or ln.razao:
                base.aprender("FORN", f"FORN|LANC|{idl}", ln.cnpj or "NOME:" + util.nucleo_razao(ln.razao), ln.cnpj,
                              ln.razao, l.credito, "LANÇAMENTO CONTABILIZADO", l.data, arquivo)
                cont["fornecedor (provisão)"] += 1
            if ln.natureza:
                base.aprender("NAT", f"NAT|LANC|{idl}", chave_natureza(ln.natureza), ln.cnpj, ln.natureza, l.debito,
                              "LANÇAMENTO CONTABILIZADO", l.data, arquivo)
                cont["natureza (provisão)"] += 1
            if ln.banco:
                base.aprender("BANCO_PROV", f"BPROV|{idl}", util.norm_txt(ln.banco), ln.cnpj, ln.banco, l.credito,
                              "LANÇAMENTO CONTABILIZADO", l.data, arquivo)
    # (b) lançamentos gerados pela integração do Fiscal -> CNPJ (via Entradas) -> conta do fornecedor
    if "FISCAL" in fontes and notas:
        por_nota: Dict[str, List[NotaEntrada]] = defaultdict(list)
        for n in notas:
            por_nota[n.nota].append(n)
        for l in lancs:
            if not l.credito:
                continue
            for num, nome in _RE_NF_FISCAL.findall(l.historico):
                cand = [n for n in por_nota.get(num.lstrip("0"), []) if util.similaridade_razao(n.fornecedor, nome) >= 0.85]
                if cand and cand[0].cnpj and not base.eh_banco(l.credito):
                    n = cand[0]
                    base.aprender("FORN", f"FORN|FISC|{n.cnpj}|{n.nota}", n.cnpj, n.cnpj, n.fornecedor, l.credito,
                                  "LANÇAMENTO DO FISCAL", l.data, arquivo)
                    cont["fornecedor (fiscal)"] += 1
                    break
    # (c) pagamentos (D fornecedor / C banco) -> confirma conta do fornecedor e mapeia o banco do ERP
    if "PAGAMENTO" in fontes and linhas:
        pag = [l for l in lancs if l.historico.startswith("REFERENTE A") and base.eh_banco(l.credito) and l.debito
               and not base.eh_banco(l.debito)]
        por_data: Dict[dt.date, List[Lancamento]] = defaultdict(list)
        for l in pag:
            por_data[l.data].append(l)
        usados = set()
        for ln in linhas:
            if not ln.data_debito or not (ln.valor_pago or ln.valor):
                continue
            nome_hist = lambda l: re.sub(r"\s+\S*\d\S*$", "", l.historico[12:])  # noqa: E731
            for l in por_data.get(ln.data_debito, []):
                if id(l) in usados:
                    continue
                if not any(util.iguais(l.valor, v, TOL) for v in (ln.valor_pago, ln.valor) if v):
                    continue
                if max(util.similaridade_razao(nome_hist(l), ln.razao),
                       util.similaridade_razao(nome_hist(l), ln.apelido)) < 0.85:
                    continue
                usados.add(id(l))
                idl = _id_linha(ln)
                if ln.banco:
                    base.aprender("BANCO", f"BANCO|{idl}", util.norm_txt(ln.banco), "", ln.banco, l.credito,
                                  "PAGAMENTO CONTABILIZADO", l.data, arquivo)
                    cont["banco (pagamento)"] += 1
                if (ln.cnpj or ln.razao) and base.eh_fornecedor(l.debito):
                    base.aprender("FORN", f"FORN|PAG|{idl}", ln.cnpj or "NOME:" + util.nucleo_razao(ln.razao),
                                  ln.cnpj, ln.razao, l.debito, "PAGAMENTO CONTABILIZADO", l.data, arquivo)
                    cont["fornecedor (pagamento)"] += 1
                break
    return dict(cont)


def aprender_credito_direto(base: BaseConhecimento) -> List[str]:
    """Banco do ERP cujas provisões são sempre creditadas na própria conta do banco -> crédito direto."""
    msgs = []
    por_banco: Dict[str, Counter] = defaultdict(Counter)
    for e in base.evid.values():
        if e.tipo == "BANCO_PROV":
            por_banco[e.chave][e.conta] += 1
    for k, cnt in por_banco.items():
        b = base.bancos.get(k)
        if not b or not b["conta"] or b["origem"] == "MANUAL":
            continue
        total = sum(cnt.values())
        no_banco = cnt.get(b["conta"], 0)
        direto = total >= 3 and no_banco / total >= 0.9
        if direto != b["direto"]:
            base.marcar_credito_direto(b["nome"], direto,
                                       f"crédito direto: {no_banco}/{total} provisões creditadas na conta do banco")
            msgs.append(f"Banco '{b['nome']}': crédito direto = {'SIM' if direto else 'NÃO'} ({no_banco}/{total})")
    return msgs


# ============================================================================================
# Resolução de contas
# ============================================================================================
def _aplicar(res: Resolucao) -> Tuple[Optional[int], str, str]:
    return res.conta, res.origem, res.confianca


def resolver(base: BaseConhecimento, ln: LinhaDespesa, op: Opcoes) -> None:
    # ---------------- DÉBITO
    if ln.deb_orig and op.manter_preenchidos:
        ln.debito, ln.origem_debito, ln.conf_debito = ln.deb_orig, "Informado na planilha", "ALTA"
    else:
        ln.debito, ln.origem_debito, ln.conf_debito = _aplicar(base.resolver_natureza(ln.natureza, ln.cnpj))
    # ---------------- CRÉDITO
    if ln.cred_orig and op.manter_preenchidos:
        ln.credito, ln.origem_credito, ln.conf_credito = ln.cred_orig, "Informado na planilha", "ALTA"
    else:
        rf = base.resolver_fornecedor(ln.cnpj, ln.razao, ln.apelido)
        banco = base.resolver_banco(ln.banco) if ln.banco else None
        if rf.conta and rf.origem.startswith("De-Para manual"):
            ln.credito, ln.origem_credito, ln.conf_credito = _aplicar(rf)
        elif banco and banco["direto"] and banco["conta"]:
            ln.credito, ln.conf_credito = banco["conta"], "ALTA"
            ln.origem_credito = f"Banco '{banco['nome']}' com crédito direto na conta do banco"
        elif rf.conta:
            ln.credito, ln.origem_credito, ln.conf_credito = _aplicar(rf)
            if rf.alternativas and len(rf.alternativas) > 1 and rf.confianca != "BAIXA":
                ln.alertas.append("Fornecedor já foi lançado em mais de uma conta: " +
                                  ", ".join(f"{c} ({n}x)" for c, n in rf.alternativas))
        elif op.credito_banco_sem_fornecedor and banco and banco["conta"]:
            ln.credito, ln.conf_credito = banco["conta"], "BAIXA"
            ln.origem_credito = f"Sem conta de fornecedor - creditado no banco do pagamento ({banco['nome']})"
    # ---------------- validações das contas
    for lado in ("debito", "credito"):
        conta = getattr(ln, lado)
        nome = "DÉBITO" if lado == "debito" else "CRÉDITO"
        if not conta:
            continue
        if not base.existe(conta):
            ln.alertas.append(f"{nome} {conta} não existe no plano de contas/lançamentos conhecidos")
            setattr(ln, f"conf_{lado}", "BAIXA")
        elif conta in base.plano and not base.plano[conta].analitica:
            ln.alertas.append(f"{nome} {conta} é conta SINTÉTICA ({base.descricao(conta)})")
            setattr(ln, f"conf_{lado}", "BAIXA")
    if ln.debito and ln.debito in base.plano and base.classificacao(ln.debito)[:1] not in ("3", "5"):
        ln.alertas.append(f"DÉBITO {ln.debito} ({base.classificacao(ln.debito)}) fora dos grupos de custo/despesa")
        ln.conf_debito = "BAIXA"
    # auditoria do De-Para: existe conta com descrição mais aderente à natureza do que a usada?
    if ln.debito and ln.natureza:
        desc_nat = re.sub(r"^\s*[\d.]+\s*-\s*", "", ln.natureza)
        atual = util.similaridade_descricao(desc_nat, base.descricao(ln.debito))
        melhor = max(((util.similaridade_descricao(desc_nat, c.descricao), c.codigo) for c in base.contas_resultado()
                      if c.codigo != ln.debito), default=(0, None))
        fora_balancete = ln.debito not in base.plano
        ch = chave_natureza(ln.natureza)
        confirmada = ln.debito in (base.nat_manual.get((ch, ln.cnpj or "*")), base.nat_manual.get((ch, "*")))
        if not confirmada and melhor[0] >= 0.9 and (atual < melhor[0] - 0.1 or fora_balancete):
            ln.alertas.append(f"Classificação a confirmar: natureza '{desc_nat}' em {ln.debito} "
                              f"({base.descricao(ln.debito)}{' - fora do balancete' if fora_balancete else ''}); "
                              f"existe a conta {melhor[1]} ({base.descricao(melhor[1])})")
    from .base_conhecimento import chave_fornecedor
    cred_confirmado = base.forn_manual.get(chave_fornecedor(ln.cnpj, ln.razao), (None,))[0] == ln.credito
    if cred_confirmado:
        pass  # conta do fornecedor confirmada no De-Para manual: sem alertas de grupo/nome
    elif ln.credito and ln.credito in base.plano and not base.eh_fornecedor(ln.credito) and not base.eh_banco(ln.credito):
        ln.alertas.append(f"CRÉDITO {ln.credito} ({base.classificacao(ln.credito)} {base.descricao(ln.credito)}) "
                          "não pertence ao grupo de FORNECEDORES nem de BANCOS")
    if ln.credito and base.eh_fornecedor(ln.credito) and not cred_confirmado:
        desc = base.descricao(ln.credito)
        sim = max(util.similaridade_razao(ln.razao, desc), util.similaridade_razao(ln.apelido, desc))
        if sim < 0.6:
            ln.alertas.append(f"CRÉDITO {ln.credito} está em nome de '{desc}' (fornecedor da parcela: {ln.razao})")
    ln.revisar_debito = ln.conf_debito in ("BAIXA", "MEDIA") or (ln.debito is None)
    ln.revisar_credito = ln.conf_credito in ("BAIXA", "MEDIA") or (ln.credito is None)
    if ln.conf_debito in ("BAIXA", "MEDIA") and ln.origem_debito:
        ln.alertas.append(f"DÉBITO a revisar: {ln.origem_debito}")
    if ln.conf_credito in ("BAIXA", "MEDIA") and ln.origem_credito:
        ln.alertas.append(f"CRÉDITO a revisar: {ln.origem_credito}")


# ============================================================================================
# Auditoria / cruzamentos
# ============================================================================================
@dataclass
class Inconsistencia:
    id: str
    numero: str
    fornecedor: str
    cnpj: str
    tipo: str
    detalhe: str
    valor_despesas: Optional[float] = None
    valor_referencia: Optional[float] = None
    diferenca: Optional[float] = None
    causa: str = ""


@dataclass
class ComparativoFiscal:
    cnpj: str
    nota: str
    fornecedor: str
    data_entrada: Optional[dt.date]
    cfops: str
    acumuladores: str
    valor_entradas: float
    retencoes: float
    valor_despesas: float
    ids: str
    debitos_despesas: str
    debitos_fiscal: str
    diferenca: float
    classificacao: str


def auditar(base: BaseConhecimento, linhas: List[LinhaDespesa], comp: str, cnpj_empresa: str,
            lancs: List[Lancamento], cob_lanc: Tuple[Optional[dt.date], Optional[dt.date]],
            notas: List[NotaEntrada], op: Opcoes) -> Tuple[List[Inconsistencia], List[ComparativoFiscal], Dict[str, int]]:
    inc: List[Inconsistencia] = []
    estat = Counter()

    def add(ln: LinhaDespesa, tipo, detalhe, vd=None, vr=None, causa=""):
        dif = round(vd - vr, 2) if vd is not None and vr is not None else None
        if tipo != "NF escriturada no Fiscal" and tipo not in " ".join(ln.alertas):
            ln.alertas.append(f"{tipo}: {detalhe}")
        inc.append(Inconsistencia(ln.id, ln.numero, ln.razao, util.formata_cnpj(ln.cnpj), tipo, detalhe, vd, vr, dif, causa))

    # ---------------- alertas de classificação gerados na resolução das contas
    for ln in linhas:
        for a in ln.alertas:
            if a.startswith("Classificação a confirmar") or "não pertence ao grupo" in a or "está em nome de" in a:
                inc.append(Inconsistencia(ln.id, ln.numero, ln.razao, util.formata_cnpj(ln.cnpj),
                                          "Classificação contábil a confirmar", a, ln.valor, None, None,
                                          "De-Para histórico diverge do plano de contas - confirme com o responsável"))

    # ---------------- isolamento e integridade
    ids = Counter(ln.id for ln in linhas if ln.id)
    vistos = set()
    for ln in linhas:
        if ln.cnpj_empresa and ln.cnpj_empresa != cnpj_empresa:
            ln.motivos.append(M_OUTRA_EMPRESA)
            add(ln, "Isolamento", f"CNPJ da empresa na linha ({util.formata_cnpj(ln.cnpj_empresa)}) difere da empresa processada")
        if ln.competencia != comp:
            ln.motivos.append(M_FORA_PERIODO)
        if ln.id and ids[ln.id] > 1:
            if ln.id in vistos:
                ln.motivos.append(M_ID_DUPLICADO)
                add(ln, "Duplicidade na origem", f"Id {ln.id} aparece {ids[ln.id]} vezes - mantida só a 1ª ocorrência",
                    ln.valor, None, "arquivo exportado em duplicidade ou dois arquivos com o mesmo período")
            vistos.add(ln.id)
        if not eh_linha_processavel(ln) or (ln.valor is not None and ln.valor <= 0):
            ln.motivos.append(M_INCOMPLETO)
            add(ln, "Dados ausentes", "Natureza, Valor parcela (> 0) e Data emissão são obrigatórios", ln.valor)
        if ln.cnpj_alerta:
            add(ln, "CNPJ/CPF do fornecedor", ln.cnpj_alerta, causa="cadastro do fornecedor no ERP")
        if not ln.cnpj:
            add(ln, "CNPJ/CPF do fornecedor", "fornecedor sem CNPJ/CPF - identificação feita pelo nome",
                causa="fornecedor estrangeiro ou cadastro incompleto")
        if ln.valor is not None and ln.valor_bruto is not None and abs(ln.valor - ln.valor_bruto) > TOL:
            add(ln, "Valor parcela x Valor bruto", "lançamento usa o VALOR PARCELA (padrão contabilizado)",
                ln.valor, ln.valor_bruto, "acréscimos/retenções no título - confira se o valor contábil deve ser o bruto")

    # parcelas idênticas (mesmo fornecedor, número, valor, natureza e data)
    assinatura = Counter((ln.cnpj, ln.numero, ln.valor, ln.natureza, ln.emissao) for ln in linhas)
    for ln in linhas:
        if assinatura[(ln.cnpj, ln.numero, ln.valor, ln.natureza, ln.emissao)] > 1 and M_ID_DUPLICADO not in ln.motivos:
            add(ln, "Parcelas idênticas", "mesmo fornecedor, documento, valor, natureza e data em mais de um Id",
                ln.valor, causa="rateio legítimo em partes iguais OU título cadastrado em duplicidade no ERP")
    # títulos diferentes com mesmo fornecedor, data, valor e natureza (possível cadastro em duplicidade)
    assin2 = defaultdict(set)
    for ln in linhas:
        assin2[(ln.cnpj or ln.razao, ln.valor, ln.natureza, ln.emissao)].add(ln.numero)
    for ln in linhas:
        nums = assin2[(ln.cnpj or ln.razao, ln.valor, ln.natureza, ln.emissao)]
        if len(nums) > 1:
            add(ln, "Possível título em duplicidade",
                f"mesmo fornecedor, data, valor e natureza em documentos diferentes ({', '.join(sorted(nums))})",
                ln.valor, causa="confirme no ERP se são despesas distintas antes de importar")
    # soma das parcelas do título acima do valor total
    tit = defaultdict(list)
    for ln in linhas:
        if ln.valor is not None and ln.valor_total:
            tit[(ln.cnpj, ln.numero, ln.valor_total)].append(ln)
    for (_c, _n, vt), grupo in tit.items():
        soma = round(sum(x.valor for x in grupo), 2)
        if soma - vt > TOL:
            for ln in grupo:
                add(ln, "Parcelas x Valor total", f"soma das parcelas do título ({soma:.2f}) maior que o Valor total",
                    soma, vt, "título com parcela duplicada ou valor total desatualizado no ERP")

    # ---------------- cruzamento com o Fiscal (Entradas)
    comparativos: List[ComparativoFiscal] = []
    if notas:
        ent = defaultdict(list)
        for n in notas:
            if n.cnpj:
                ent[(n.cnpj, n.nota)].append(n)
        deb_fiscal = _debitos_fiscais(lancs, notas)
        grupos = defaultdict(list)
        for ln in linhas:
            if ln.cnpj and ln.nf_num and (ln.cnpj, ln.nf_num) in ent and M_OUTRA_EMPRESA not in ln.motivos:
                grupos[(ln.cnpj, ln.nf_num)].append(ln)
        for chave, grupo in sorted(grupos.items()):
            ns = ent[chave]
            v_ent = round(sum(n.valor_contabil for n in ns), 2)
            ret = round(sum(n.retencoes for n in ns), 2)
            v_desp = round(sum(x.valor or 0 for x in grupo), 2)
            dif = round(v_desp - v_ent, 2)
            if abs(dif) < 0.005:
                cl = "VALORES IGUAIS"
            elif abs(dif) <= TOL:
                cl = "ARREDONDAMENTO (até R$ 0,02)"
            elif ret and abs(v_desp - (v_ent - ret)) <= TOL:
                cl = f"DESPESAS PELO VALOR LÍQUIDO (retenções R$ {ret:,.2f})"
            elif v_desp < v_ent:
                cl = "DESPESAS MENOR QUE A NOTA (parcelas em outro período/arquivo?)"
            else:
                cl = "DIVERGENTE - DESPESAS MAIOR QUE A NOTA"
            d_desp = sorted({x.debito for x in grupo if x.debito})
            d_fis = sorted(deb_fiscal.get(chave, set()))
            if d_fis and d_desp and set(d_desp) != set(d_fis):
                cl += " | CLASSIFICAÇÃO DIFERENTE DO FISCAL"
            comparativos.append(ComparativoFiscal(
                chave[0], chave[1], ns[0].fornecedor, ns[0].data_entrada, ", ".join(sorted({n.cfop for n in ns})),
                ", ".join(sorted({n.acumulador for n in ns})), v_ent, ret, v_desp, ", ".join(x.id for x in grupo),
                ", ".join(map(str, d_desp)), ", ".join(map(str, d_fis)), dif, cl))
            for x in grupo:
                x.fiscal = (f"NF {chave[1]} nas Entradas em {ns[0].data_entrada:%d/%m/%Y} (VC {v_ent:,.2f}; "
                            f"CFOP {', '.join(sorted({n.cfop for n in ns}))}; Acum. {', '.join(sorted({n.acumulador for n in ns}))})"
                            if ns[0].data_entrada else f"NF {chave[1]} nas Entradas")
                if op.segregar_fiscal:
                    x.motivos.append(M_FISCAL)
                add(x, "NF escriturada no Fiscal", "a integração fiscal já gera o lançamento desta NF; importar a parcela "
                    "duplicaria despesa e fornecedor" + (" (SEGREGADA)" if op.segregar_fiscal else " (MANTIDA por opção)"),
                    v_desp, v_ent, cl)
                estat["nf_fiscal"] += 1

    # ---------------- verificação de duplicidade contábil (Lançamentos)
    ini, fim = cob_lanc
    cobertas = [i for i, ln in enumerate(linhas) if ln.emissao and ini and fim and ini <= ln.emissao <= fim
                and ln.debito and ln.credito and M_OUTRA_EMPRESA not in ln.motivos]
    estat["sem_verificacao_lanc"] = sum(1 for ln in linhas if ln.emissao and not (ini and fim and ini <= ln.emissao <= fim))
    if lancs and cobertas:
        sub = [linhas[i] for i in cobertas]
        vinc = vincular_provisoes(sub, lancs, "final")
        for j, (l, tipo) in vinc.items():
            ln = sub[j]
            ln.lancamento = f"{l.data:%d/%m/%Y} D {l.debito} C {l.credito} R$ {l.valor:,.2f} ({tipo}) - linha {l.linha}"
            if op.segregar_lancados:
                ln.motivos.append(M_JA_LANCADO)
            estat["ja_lancado"] += 1
            if tipo == "arredondamento":
                add(ln, "Lançamento existente (arredondamento)", "valor difere até R$ 0,02 do lançamento existente",
                    ln.valor, l.valor, "arredondamento")
        # mesma data/valor/débito com crédito diferente (lançado em outra conta)
        restantes = [ln for j, ln in enumerate(sub) if j not in vinc]
        por_data = defaultdict(list)
        for l in lancs:
            por_data[l.data].append(l)
        for ln in restantes:
            for l in por_data.get(ln.emissao, []):
                if abs(l.valor - (ln.valor or 0)) <= TOL and _contem_nf(l.historico, ln) and (
                        l.debito != ln.debito or l.credito != ln.credito):
                    ln.lancamento = (f"{l.data:%d/%m/%Y} D {l.debito} C {l.credito} R$ {l.valor:,.2f} "
                                     f"(MESMA NF/VALOR, CONTAS DIFERENTES) - linha {l.linha}")
                    if op.segregar_lancados:
                        ln.motivos.append(M_JA_LANCADO)
                    estat["ja_lancado_contas_diferentes"] += 1
                    add(ln, "Lançado com contas diferentes",
                        f"contabilizado como D {l.debito} / C {l.credito}; motor definiu D {ln.debito} / C {ln.credito}",
                        ln.valor, l.valor, "conta reclassificada na contabilidade ou De-Para desatualizado")
                    break
    return inc, comparativos, dict(estat)


def _debitos_fiscais(lancs: List[Lancamento], notas: List[NotaEntrada]) -> Dict[Tuple[str, str], set]:
    """Contas de DÉBITO usadas nos lançamentos gerados pelo Fiscal, por (CNPJ, NF)."""
    por_nota = defaultdict(list)
    for n in notas:
        por_nota[n.nota].append(n)
    out: Dict[Tuple[str, str], set] = defaultdict(set)
    for l in lancs:
        if not l.debito:
            continue
        for num, nome in _RE_NF_FISCAL.findall(l.historico):
            for n in por_nota.get(num.lstrip("0"), []):
                if n.cnpj and util.similaridade_razao(n.fornecedor, nome) >= 0.85:
                    out[(n.cnpj, n.nota)].add(l.debito)
    return out


def classificar(linhas: List[LinhaDespesa]) -> None:
    for ln in linhas:
        if ln.debito is None or ln.credito is None:
            ln.status = "PENDENTE"
            if M_PENDENTE not in ln.motivos:
                ln.motivos.append(M_PENDENTE)
        elif ln.revisar_debito or ln.revisar_credito:
            ln.status = "REVISAR"
        else:
            ln.status = "OK"
        ln.destino = "SEGREGADO" if ln.motivos else "IMPORTAR"
