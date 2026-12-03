"""Orquestração ponta a ponta (usada pela interface gráfica e pela linha de comando)."""
from __future__ import annotations

import datetime as dt
import logging
import re
import traceback
from contextlib import ExitStack
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import VERSAO, exportador, regras, util
from .base_conhecimento import BaseConhecimento
from .leitores import ArquivoIdentificado, Lancamento, NotaEntrada, identificar
from .seguranca import ErroIntegridade, carregar_config, conferir_lancamentos, dec, trava_base

Progresso = Callable[[str, Optional[float]], None]
log = logging.getLogger("despesas_auto")


@dataclass
class Inventario:
    pasta: Path
    arquivos: List[ArquivoIdentificado] = field(default_factory=list)

    def por_tipo(self, tipo: str) -> List[ArquivoIdentificado]:
        return [a for a in self.arquivos if a.tipo == tipo]

    @property
    def empresas(self) -> Dict[str, str]:
        out = {}
        for a in self.arquivos:
            if a.tipo in ("BALANCETE", "LANCAMENTOS", "ENTRADAS") and a.cabecalho.cnpj:
                out.setdefault(a.cabecalho.cnpj, a.cabecalho.empresa)
        return out

    @property
    def competencias(self) -> List[str]:
        cont = Counter()
        for a in self.por_tipo("DESPESAS"):
            for ln in regras.extrair_linhas(a.dados):
                if regras.eh_linha_processavel(ln):
                    cont[ln.competencia] += 1
        if not cont:  # sem planilha de despesas: competências dos Lançamentos (modo montagem)
            for a in self.por_tipo("LANCAMENTOS"):
                for l in a.dados:
                    cont[util.competencia(l.data)] += 1
        return [c for c, _ in sorted(cont.items(), key=lambda kv: util.comp_para_pasta(kv[0]))]


@dataclass
class ResultadoCompetencia:
    competencia: str
    arquivo_despesas: Optional[Path]
    arquivo_conferencia: Path
    arquivo_log: Path
    linhas: int
    importar: int
    segregadas: int
    ok: int
    revisar: int
    pendente: int
    total_origem: float
    total_importar: float
    total_segregado: float
    batimento_ok: bool


@dataclass
class Resultado:
    cnpj: str
    empresa: str
    competencias: List[ResultadoCompetencia] = field(default_factory=list)
    avisos: List[str] = field(default_factory=list)
    pasta_saida: Optional[Path] = None


def empresas_na_base(pasta_base: Path) -> Dict[str, str]:
    """Empresas que já possuem base de conhecimento (plano de contas salvo)."""
    out = {}
    pasta_base = Path(pasta_base)
    if pasta_base.is_dir():
        for d in sorted(pasta_base.iterdir()):
            if d.is_dir() and re.fullmatch(r"\d{14}|\d{11}", d.name) and (d / "plano_contas.csv").exists():
                nome = (d / "empresa.txt").read_text(encoding="utf-8").strip() if (d / "empresa.txt").exists() else ""
                out[d.name] = nome
    return out


def inventariar(pasta: Path, progresso: Optional[Progresso] = None, ignorar: Tuple[Path, ...] = ()) -> Inventario:
    pasta = Path(pasta)
    if not pasta.is_dir():
        raise FileNotFoundError(f"Pasta não encontrada: {pasta}")
    ign = {p.resolve() for p in ignorar}
    gerados = re.compile(r"^(Despesas9|Despesas|Conferencia|Log)_\d{11,14}_")  # saídas da própria automação
    arquivos = sorted(p for p in pasta.iterdir()
                      if p.is_file() and not p.name.startswith(("~$", "~tmp_", ".")) and p.resolve() not in ign
                      and not gerados.match(p.name)
                      and p.suffix.lower() in {".xls", ".xlsx", ".xlsm", ".xlsb", ".ods", ".csv", ".txt"})
    inv = Inventario(pasta)
    if not arquivos:
        raise FileNotFoundError("A pasta não contém planilhas (.xls, .xlsx, .csv).")
    for i, p in enumerate(arquivos, start=1):
        if progresso:
            progresso(f"Lendo {p.name} ...", i / (len(arquivos) + 1) * 0.3)
        inv.arquivos.extend(identificar(p))
    return inv


def processar(inv: Inventario, pasta_saida: Path, pasta_base: Path, modelo: Path, cnpj: Optional[str] = None,
              competencias: Optional[List[str]] = None, opcoes: Optional[regras.Opcoes] = None,
              progresso: Optional[Progresso] = None) -> Resultado:
    """Processa a pasta. A base da empresa fica travada durante a execução (2 usuários na rede não se sobrescrevem)."""
    with ExitStack() as pilha:
        return _processar(inv, pasta_saida, pasta_base, modelo, cnpj, competencias, opcoes, progresso, pilha)


def _processar(inv: Inventario, pasta_saida: Path, pasta_base: Path, modelo: Path, cnpj: Optional[str],
               competencias: Optional[List[str]], opcoes: Optional[regras.Opcoes],
               progresso: Optional[Progresso], pilha: ExitStack) -> Resultado:
    op = opcoes or regras.Opcoes()
    p = progresso or (lambda m, f=None: None)
    empresas = inv.empresas
    # ---------------------------------------------------------------- 1. empresa (isolamento)
    if cnpj:
        cnpj = util.norm_documento(cnpj)[0]
    elif len(empresas) == 1:
        cnpj = next(iter(empresas))
    elif not empresas:
        raise ValueError("Nenhum relatório do ERP (Balancete/Lançamentos/Entradas) identificou o CNPJ da empresa. "
                         "Selecione a empresa (base salva) na tela ou use --cnpj, ou inclua um relatório do ERP.")
    else:
        raise ValueError("A pasta contém relatórios de mais de uma empresa: "
                         + "; ".join(f"{util.formata_cnpj(c)} {n}" for c, n in empresas.items())
                         + ". Selecione a empresa a processar.")
    empresa = empresas.get(cnpj) or empresas_na_base(pasta_base).get(cnpj, "")
    res = Resultado(cnpj, empresa)
    tabela_arquivos: List[list] = []

    def registra(a: ArquivoIdentificado, situacao: str, motivo: str, registros="", totais=""):
        tabela_arquivos.append([a.caminho.name, a.motivo.replace("aba ", "").strip("'") if a.tipo != "IGNORADO" else "",
                                a.tipo, a.cabecalho.empresa, util.formata_cnpj(a.cabecalho.cnpj) if a.cabecalho.cnpj else "",
                                a.cabecalho.periodo_txt, registros, totais, situacao, motivo])

    erp_ok: Dict[str, List[ArquivoIdentificado]] = defaultdict(list)
    for a in inv.arquivos:
        if a.tipo == "IGNORADO":
            registra(a, "DESCARTADO", a.motivo)
        elif a.tipo in ("BALANCETE", "LANCAMENTOS", "ENTRADAS"):
            if a.cabecalho.cnpj and a.cabecalho.cnpj != cnpj:
                registra(a, "DESCARTADO", "pertence a outra empresa (isolamento por CNPJ)")
            else:
                erp_ok[a.tipo].append(a)
    # ---------------------------------------------------------------- 2. base de conhecimento
    p("Carregando base de conhecimento da empresa ...", 0.35)
    pilha.enter_context(trava_base(Path(pasta_base) / cnpj))
    base = BaseConhecimento(pasta_base, cnpj).carregar()
    cfg = carregar_config(base.pasta)
    res.avisos += base.avisos
    for a in sorted(erp_ok["BALANCETE"], key=lambda x: x.cabecalho.periodo_fim or dt.date.min):
        base.atualizar_plano(a.dados)
        registra(a, "UTILIZADO", "plano de contas / validação de contas", f"{a.totais.get('contas')} contas",
                 f"{a.totais.get('analiticas')} analíticas")
    if not base.plano:
        raise ValueError("Plano de contas indisponível: inclua o Balancete do ERP na pasta (necessário no 1º uso).")

    # ---------------------------------------------------------------- 3. Despesas (alvo e aprendizado)
    todas: List[regras.LinhaDespesa] = []
    for a in inv.por_tipo("DESPESAS"):
        lns = regras.extrair_linhas(a.dados)
        proc = [x for x in lns if regras.eh_linha_processavel(x)]
        aprend = regras.aprender_de_despesas(base, lns)
        papel = []
        if proc:
            papel.append(f"{len(proc)} parcelas a processar")
        if aprend:
            papel.append(f"{aprend} contas validadas aprendidas")
        tot = sum(x.valor or 0 for x in proc)
        registra(a, "UTILIZADO" if (proc or aprend) else "DESCARTADO",
                 "; ".join(papel) or "sem parcelas processáveis nem contas preenchidas",
                 f"{len(lns)} linhas", f"Soma Valor parcela = {tot:,.2f}" + (f" | encoding {a.encoding}" if a.encoding else ""))
        todas += proc
    modo_montagem = not todas
    if modo_montagem and not erp_ok["LANCAMENTOS"]:
        raise ValueError("Nenhuma planilha de Despesas e nenhum relatório de Lançamentos do ERP na pasta: "
                         "inclua os Lançamentos do mês para montar a Despesas.")

    # ---------------------------------------------------------------- 4. Lançamentos e Entradas
    lancs: List[Lancamento] = []
    cob_lanc: List[Tuple[dt.date, dt.date]] = []
    notas: List[NotaEntrada] = []
    for a in erp_ok["ENTRADAS"]:
        soma = round(sum(n.valor_contabil for n in a.dados), 2)
        ctrl = a.totais.get("valor_contabil")
        bate = ctrl is None or abs(soma - ctrl) <= 0.01
        notas += a.dados
        registra(a, "UTILIZADO", "cruzamento NF Fiscal x Despesas", f"{len(a.dados)} notas",
                 f"Valor contábil {soma:,.2f} x Total Geral {ctrl if ctrl is not None else 0:,.2f} -> "
                 + ("OK" if bate else "DIVERGENTE"))
        if not bate:
            res.avisos.append(f"{a.caminho.name}: soma das notas ({soma:,.2f}) difere do Total Geral ({ctrl:,.2f})")
    # Razão convertido (autorizado em 23/11/2026): o relatório Lançamentos tem prioridade no período que ele cobre;
    # do Razão entram só os lançamentos de fora desse período (evita contar o mesmo lançamento duas vezes).
    cob_relatorio = [(a.cabecalho.periodo_ini, a.cabecalho.periodo_fim) for a in erp_ok["LANCAMENTOS"]
                     if (a.totais or {}).get("origem") != "RAZAO" and a.cabecalho.periodo_ini]
    for a in erp_ok["LANCAMENTOS"]:
        if (a.totais or {}).get("origem") == "RAZAO" and cob_relatorio:
            antes = len(a.dados)
            a.dados = [l for l in a.dados if not any(i <= l.data <= f for i, f in cob_relatorio)]
            if antes != len(a.dados):
                res.avisos.append(f"{a.caminho.name}: {antes - len(a.dados)} lançamento(s) do Razão no período do "
                                  "relatório Lançamentos foram ignorados (vale o Lançamentos)")
    for a in erp_ok["LANCAMENTOS"]:
        deb = round(sum(l.valor for l in a.dados if l.debito), 2)
        cre = round(sum(l.valor for l in a.dados if l.credito), 2)
        td, tc = a.totais.get("total_debitos"), a.totais.get("total_creditos")
        # conferência com o rodapé: débitos, créditos e quantidade; bloqueia se configurado (config.json)
        avisos_rodape = conferir_lancamentos(
            a.caminho.name, (dec(l.valor) for l in a.dados if l.debito), (dec(l.valor) for l in a.dados if l.credito),
            a.totais, dec(cfg["tolerancia_rodape"]), cfg["bloquear_se_rodape_divergir"], qtd_lidos=len(a.dados))
        bate = not avisos_rodape
        lancs += a.dados
        if a.cabecalho.periodo_ini:
            cob_lanc.append((a.cabecalho.periodo_ini, a.cabecalho.periodo_fim))
        registra(a, "UTILIZADO", "aprendizado de contas + verificação de duplicidade", f"{len(a.dados)} lançamentos",
                 f"D {deb:,.2f} / C {cre:,.2f} x rodapé D {td or 0:,.2f} / C {tc or 0:,.2f} -> " + ("OK" if bate else "DIVERGENTE"))
        res.avisos += avisos_rodape
    p("Aprendendo com lançamentos contabilizados ...", 0.45)
    novas_extra = regras.registrar_contas_extra(base, lancs)
    base.mapear_bancos({x.banco for x in todas})
    cont_aprend = regras.aprender_de_lancamentos(base, todas, lancs, notas, "Lançamentos")
    base.mapear_bancos({x.banco for x in todas})  # reavalia com evidências de pagamento
    msgs_banco = regras.aprender_credito_direto(base)

    if modo_montagem:
        comps = competencias or sorted({util.competencia(l.data) for l in lancs}, key=util.comp_para_pasta)
        pasta_emp = Path(pasta_saida) / f"{cnpj}"
        res.pasta_saida = pasta_emp
        for k, comp in enumerate(comps):
            p(f"Montando a Despesas de {comp} a partir do ERP ...", 0.5 + 0.45 * k / max(1, len(comps)))
            res.competencias.append(_montar_comp(comp, base, lancs, notas, pasta_emp, modelo, cnpj, empresa,
                                                 tabela_arquivos, inv.pasta, res.avisos, cfg))
        base.salvar()
        if empresa:
            (base.pasta / "empresa.txt").write_text(empresa, encoding="utf-8")
        p("Concluído.", 1.0)
        return res

    # ---------------------------------------------------------------- 5. processamento por competência
    por_comp: Dict[str, List[regras.LinhaDespesa]] = defaultdict(list)
    for x in todas:
        por_comp[x.competencia].append(x)
    alvo = sorted(competencias or por_comp.keys(), key=util.comp_para_pasta)
    nao_proc = sorted(set(por_comp) - set(alvo), key=util.comp_para_pasta)
    if nao_proc:
        res.avisos.append("Competências presentes e NÃO processadas (não selecionadas): " + ", ".join(nao_proc))
    pasta_emp = Path(pasta_saida) / f"{cnpj}"
    res.pasta_saida = pasta_emp
    for k, comp in enumerate(alvo):
        linhas = por_comp.get(comp, [])
        if not linhas:
            res.avisos.append(f"Competência {comp}: nenhuma parcela encontrada.")
            continue
        p(f"Processando competência {comp} ({len(linhas)} parcelas) ...", 0.5 + 0.45 * k / max(1, len(alvo)))
        rc = _processar_comp(comp, linhas, base, lancs, cob_lanc, notas, op, pasta_emp, modelo, cnpj, empresa,
                             tabela_arquivos, cont_aprend, novas_extra, msgs_banco, inv.pasta, res.avisos)
        res.competencias.append(rc)
    base.salvar()
    if empresa:
        (base.pasta / "empresa.txt").write_text(empresa, encoding="utf-8")
    p("Concluído.", 1.0)
    return res


def _processar_comp(comp, linhas, base, lancs, cob_lanc, notas, op, pasta_emp, modelo, cnpj, empresa,
                    tabela_arquivos, cont_aprend, novas_extra, msgs_banco, pasta_entrada, avisos) -> ResultadoCompetencia:
    for ln in linhas:
        regras.resolver(base, ln, op)
    ini = min((c[0] for c in cob_lanc), default=None)
    fim = max((c[1] for c in cob_lanc), default=None)
    notas_comp = notas  # NF pode ter emissão anterior; o vínculo é por CNPJ + número
    inc, comparativos, estat = regras.auditar(base, linhas, comp, cnpj, lancs, (ini, fim), notas_comp, op)
    regras.classificar(linhas)

    importar = [x for x in linhas if x.destino == "IMPORTAR"]
    segreg = [x for x in linhas if x.destino == "SEGREGADO"]
    t_origem = round(sum(x.valor or 0 for x in linhas), 2)
    t_imp = round(sum(x.valor or 0 for x in importar), 2)
    t_seg = round(sum(x.valor or 0 for x in segreg), 2)
    batimento = abs(t_origem - (t_imp + t_seg)) < 0.005 and len(linhas) == len(importar) + len(segreg)
    st = Counter(x.status for x in linhas)
    st_imp = Counter(x.status for x in importar)
    motivos = Counter(x.motivo_principal for x in segreg)

    pasta = pasta_emp / util.comp_para_pasta(comp)
    sufixo = f"{cnpj}_{util.comp_para_pasta(comp)}"
    arq_desp = pasta / f"Despesas9_{sufixo}.xlsx"
    arq_seg = pasta / f"Despesas9_{sufixo}_SEGREGADOS.xlsx"
    arq_conf = pasta / f"Conferencia_{sufixo}.xlsx"
    arq_log = pasta / f"Log_{sufixo}_{dt.datetime.now():%Y%m%d_%H%M%S}.txt"

    exportador.gravar_despesas(modelo, importar, arq_desp)
    if segreg:
        exportador.gravar_despesas(modelo, segreg, arq_seg, coluna_motivo=True)
    elif arq_seg.exists():
        arq_seg.unlink()

    ok_txt = lambda b: "OK" if b else "DIVERGENTE"  # noqa: E731
    resumo: List[tuple] = [
        ("AUTOMAÇÃO DESPESAS9 - RELATÓRIO DE CONFERÊNCIA", None),
        ("Versão / processado em", f"{VERSAO} / {util.agora_txt()}"),
        ("Empresa", f"{empresa} - CNPJ {util.formata_cnpj(cnpj)}"),
        ("Competência (mês da Data de emissão)", comp),
        ("Pasta de entrada", str(pasta_entrada)),
        ("TOTAIS E BATIMENTO", None),
        ("Parcelas da competência (origem)", len(linhas)),
        ("Valor total das parcelas (origem) R$", t_origem),
        ("Parcelas para IMPORTAR", len(importar)),
        ("Valor para IMPORTAR R$", t_imp),
        ("Parcelas SEGREGADAS", len(segreg)),
        ("Valor SEGREGADO R$", t_seg),
        ("Batimento origem = importar + segregado", ok_txt(batimento) + f" ({t_origem:,.2f} = {t_imp:,.2f} + {t_seg:,.2f})"),
        ("STATUS DAS CONTAS (todas as parcelas)", None),
        ("OK (contas definidas com alta confiança)", st.get("OK", 0)),
        ("REVISAR (sugestão - células em laranja na planilha)", st.get("REVISAR", 0)),
        ("PENDENTE (sem conta - segregada)", st.get("PENDENTE", 0)),
        ("Na planilha de importação: OK / REVISAR", f"{st_imp.get('OK', 0)} / {st_imp.get('REVISAR', 0)}"),
        ("MOTIVOS DE SEGREGAÇÃO", None),
    ]
    for m in regras.PRIORIDADE:
        if motivos.get(m):
            v = round(sum(x.valor or 0 for x in segreg if x.motivo_principal == m), 2)
            resumo.append((m, f"{motivos[m]} parcela(s) - R$ {v:,.2f}"))
    if not motivos:
        resumo.append(("Nenhuma parcela segregada", ""))
    resumo += [
        ("CRUZAMENTOS", None),
        ("NFs da Despesas encontradas nas Entradas (Fiscal)", f"{len(comparativos)} NF(s) / {estat.get('nf_fiscal', 0)} parcela(s)"),
        ("Parcelas já existentes nos Lançamentos", estat.get("ja_lancado", 0)),
        ("Parcelas lançadas com contas diferentes", estat.get("ja_lancado_contas_diferentes", 0)),
        ("Parcelas sem verificação de duplicidade (fora do período dos Lançamentos)", estat.get("sem_verificacao_lanc", 0)),
        ("Inconsistências listadas", len(inc)),
        ("APRENDIZADO / BASE DE CONHECIMENTO", None),
        ("Pasta da base", str(base.pasta)),
        ("Novas evidências aprendidas nesta execução", base.novas_evidencias),
        ("Vínculos aprendidos nos Lançamentos", ", ".join(f"{k}: {v}" for k, v in cont_aprend.items()) or "-"),
        ("Contas fora do balancete registradas", novas_extra),
    ] + [("Banco", m) for m in msgs_banco]
    if avisos:
        resumo.append(("AVISOS", None))
        resumo += [("Aviso", a) for a in avisos]
    resumo += [("SAÍDAS", None), ("Planilha para importação", arq_desp.name),
               ("Planilha de segregados", arq_seg.name if segreg else "(não gerada - nenhuma parcela segregada)"),
               ("Log", arq_log.name)]

    exportador.gravar_conferencia(arq_conf, resumo, tabela_arquivos, linhas, inc, comparativos, base)

    # ---------------- log texto
    L = ["=" * 100, f"AUTOMAÇÃO DESPESAS9 v{VERSAO} - LOG DE CONFERÊNCIA", "=" * 100]
    for k, v in resumo:
        L.append(f"\n[{k}]" if v is None else f"  {k}: {v}")
    L.append("\n[ARQUIVOS ANALISADOS]")
    for a in tabela_arquivos:
        L.append(f"  {a[8]:<11} {a[2]:<12} {a[0]} | {a[3]} {a[4]} {a[5]} | {a[6]} | {a[7]} | {a[9]}")
    L.append("\n[INCONSISTÊNCIAS - DETALHE INDIVIDUAL]")
    for i in inc:
        L.append(f"  Id {i.id} | {i.numero} | {i.fornecedor[:35]} | {i.tipo}: {i.detalhe}"
                 + (f" | Despesas {i.valor_despesas:,.2f}" if i.valor_despesas is not None else "")
                 + (f" x Ref. {i.valor_referencia:,.2f} = dif. {i.diferenca:,.2f}" if i.valor_referencia is not None else "")
                 + (f" | causa: {i.causa}" if i.causa else ""))
    L.append("\n[PARCELAS - DECISÃO]")
    for x in linhas:
        L.append(f"  {x.destino:<9} {x.status:<8} Id {x.id:<6} {x.numero:<18} R$ {x.valor or 0:>12,.2f}  "
                 f"D {x.debito or '-':<6} C {x.credito or '-':<6} {x.razao[:30]:<30} {' | '.join(x.motivos)}")
    exportador.gravar_log(arq_log, L)
    return ResultadoCompetencia(comp, arq_desp, arq_conf, arq_log, len(linhas), len(importar), len(segreg),
                                st.get("OK", 0), st.get("REVISAR", 0), st.get("PENDENTE", 0), t_origem, t_imp, t_seg,
                                batimento)


def configurar_log_tecnico(pasta_logs: Path) -> Path:
    """Log técnico (traceback completo) em arquivo; mensagens amigáveis ficam na tela."""
    pasta_logs.mkdir(parents=True, exist_ok=True)
    caminho = pasta_logs / f"tecnico_{dt.datetime.now():%Y%m%d_%H%M%S}.log"
    h = logging.FileHandler(caminho, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    raiz = logging.getLogger("despesas_auto")
    raiz.handlers = [h]
    raiz.setLevel(logging.INFO)
    return caminho


def mensagem_amigavel(exc: BaseException) -> str:
    log.error("Falha na execução:\n%s", "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
    if isinstance(exc, exportador.ErroGravacao):
        return str(exc)
    if isinstance(exc, (TimeoutError, ErroIntegridade)):
        return str(exc)
    if isinstance(exc, PermissionError):
        return f"Sem permissão para acessar '{getattr(exc, 'filename', '')}'. Feche o arquivo no Excel e tente novamente."
    if isinstance(exc, (ValueError, FileNotFoundError)):
        return str(exc)
    return f"Erro inesperado ({type(exc).__name__}: {exc}). Detalhes técnicos gravados no log."


def _montar_comp(comp, base, lancs, notas, pasta_emp, modelo, cnpj, empresa, tabela_arquivos, pasta_entrada,
                 avisos, cfg=None) -> ResultadoCompetencia:
    """Monta a planilha Despesas da competência só com Lançamentos/Entradas/Balancete do ERP."""
    from . import montador
    linhas, tot = montador.montar(base, lancs, notas, comp, modelo, cfg)
    pasta = pasta_emp / util.comp_para_pasta(comp)
    sufixo = f"{cnpj}_{util.comp_para_pasta(comp)}"
    arq_desp = pasta / f"Despesas_{sufixo}.xlsx"
    arq_conf = pasta / f"Conferencia_{sufixo}.xlsx"
    arq_log = pasta / f"Log_{sufixo}_{dt.datetime.now():%Y%m%d_%H%M%S}.txt"
    if not linhas:
        avisos.append(f"Competência {comp}: nenhum lançamento de despesa encontrado nos Lançamentos.")
    exportador.gravar_despesas(modelo, linhas, arq_desp, marcar_revisao=False)
    inc = [regras.Inconsistencia("", x.numero, x.razao, util.formata_cnpj(x.cnpj), "Dado a completar", a, x.valor)
           for x in linhas for a in x.alertas]
    total = tot["valor"]
    resumo = [
        ("AUTOMAÇÃO DESPESAS - MONTAGEM A PARTIR DO ERP", None),
        ("Versão / processado em", f"{VERSAO} / {util.agora_txt()}"),
        ("Empresa", f"{empresa} - CNPJ {util.formata_cnpj(cnpj)}"),
        ("Competência", comp),
        ("Pasta de entrada", str(pasta_entrada)),
        ("TOTAIS", None),
        ("Lançamentos do mês lidos", tot["lancamentos_mes"]),
        ("Linhas de despesa montadas", tot["despesas"]),
        ("Valor total das despesas R$", total),
        ("Com CNPJ do fornecedor", f"{tot['com_cnpj']} de {tot['despesas']}"),
        ("Com Natureza sugerida pelo histórico", f"{tot['com_natureza']} de {tot['despesas']}"),
        ("Com pagamento localizado (Data baixa / Banco)", f"{tot['com_pagamento']} de {tot['despesas']}"),
        ("REGRAS", None),
        ("Origem das linhas", "Lançamentos 'REFERENTE A ...' com débito em custo/despesa (grupos 3 e 5) e crédito em "
                              "fornecedor/banco; fora: folha, impostos, integração fiscal e financeiras"),
        ("DÉBITO / CRÉDITO", "contas do próprio lançamento no ERP"),
        ("Colunas em branco", "Id, Centro de custo, O.S, Pedido de compra, aprovação e demais sem fonte no ERP"),
    ]
    if avisos:
        resumo.append(("AVISOS", None))
        resumo += [("Aviso", a) for a in avisos]
    resumo += [("SAÍDAS", None), ("Planilha Despesas montada", arq_desp.name), ("Log", arq_log.name)]
    exportador.gravar_conferencia(arq_conf, resumo, tabela_arquivos, linhas, inc, [], base)
    L = ["=" * 100, f"AUTOMAÇÃO DESPESAS v{VERSAO} - MONTAGEM A PARTIR DO ERP", "=" * 100]
    for k, v in resumo:
        L.append(f"\n[{k}]" if v is None else f"  {k}: {v}")
    L.append("\n[LINHAS MONTADAS]")
    for x in linhas:
        L.append(f"  {x.emissao:%d/%m/%Y} {x.numero:<18} R$ {x.valor:>12,.2f}  D {x.debito:<6} C {x.credito:<6} "
                 f"{x.razao[:35]:<35} {x.cnpj:<14} {x.natureza[:40]}")
    exportador.gravar_log(arq_log, L)
    return ResultadoCompetencia(comp, arq_desp, arq_conf, arq_log, len(linhas), len(linhas), 0, len(linhas), 0, 0,
                                total, total, 0.0, True)
