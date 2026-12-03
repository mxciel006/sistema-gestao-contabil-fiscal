"""Base de conhecimento (De-Para) persistente e isolada por empresa (CNPJ).

Estrutura em disco:  <pasta_base>/<CNPJ_EMPRESA>/
    evidencias_aprendidas.csv      aprendizado automático (NÃO editar) - idempotente por ID de evidência
    depara_fornecedores_manual.csv correções manuais: CNPJ/CPF do fornecedor -> conta CRÉDITO (prioridade máxima)
    depara_naturezas_manual.csv    correções manuais: Natureza (+ fornecedor opcional) -> conta DÉBITO
    bancos.csv                     banco do ERP -> conta contábil do banco (+ regra de crédito direto)
    plano_contas.csv               último plano de contas conhecido (vindo do Balancete)
    contas_extra.csv               contas vistas em lançamentos mas ausentes no balancete enviado

Princípio: a automação só aprende com informação VALIDADA (valores digitados pelo usuário na
Despesas e lançamentos já contabilizados no ERP). O que o motor sugere nunca realimenta a
base, evitando que um erro se propague sozinho.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from . import util
from .leitores import Conta

ARQ_EVID = "evidencias_aprendidas.csv"
ARQ_FORN_MANUAL = "depara_fornecedores_manual.csv"
ARQ_NAT_MANUAL = "depara_naturezas_manual.csv"
ARQ_BANCOS = "bancos.csv"
ARQ_PLANO = "plano_contas.csv"
ARQ_EXTRA = "contas_extra.csv"

CAB_EVID = ["ID_EVIDENCIA", "TIPO", "CHAVE", "CNPJ_FORNECEDOR", "NOME_OU_NATUREZA", "CONTA", "FONTE",
            "DATA_REFERENCIA", "ARQUIVO", "REGISTRADO_EM"]
CAB_FORN_MANUAL = ["CNPJ_CPF_FORNECEDOR", "NOME_FORNECEDOR (opcional)", "CONTA_CREDITO", "OBSERVACAO"]
CAB_NAT_MANUAL = ["NATUREZA (ex.: 04.05.06 - Água e Esgoto)", "CNPJ_FORNECEDOR (vazio = qualquer)",
                  "CONTA_DEBITO", "OBSERVACAO"]
CAB_BANCOS = ["BANCO_ERP", "CONTA_CONTABIL", "CREDITO_DIRETO_NO_BANCO (S/N)", "ORIGEM (AUTO/MANUAL)", "OBSERVACAO"]
CAB_PLANO = ["CODIGO", "CLASSIFICACAO", "DESCRICAO", "ANALITICA", "ORIGEM", "ATUALIZADO_EM"]
CAB_EXTRA = ["CODIGO", "DESCRICAO", "ORIGEM", "ATUALIZADO_EM"]

# Linhas de exemplo (comentadas com '#') gravadas na criação dos arquivos editáveis
EXEMPLOS = {
    ARQ_FORN_MANUAL: [["# exemplo: 12345678000199", "FORNECEDOR EXEMPLO LTDA", "1234",
                       "linhas iniciadas com # são ignoradas; esta tabela tem prioridade sobre o aprendizado"]],
    ARQ_NAT_MANUAL: [["# exemplo: 04.02.04 - Veículos, Seguros, manutenção, encargos e demais", "11222333000181", "1125",
                      "CNPJ vazio = vale para qualquer fornecedor desta natureza"]],
}

# Apelidos usuais de bancos no ERP -> termo da descrição da conta no plano
ALIAS_BANCOS = {"BB": "BANCO DO BRASIL", "CEF": "CAIXA ECONOMICA", "CAIXA": "CAIXA ECONOMICA",
                "ITAU UNIBANCO": "ITAU", "BANCO INTER": "INTER", "NUBANK": "NU PAGAMENTOS"}


def chave_natureza(natureza) -> str:
    """Chave estável da natureza: o código hierárquico ("04.05.06"), ou o texto normalizado."""
    s = str(natureza or "").strip()
    m = re.match(r"^\s*(\d+(?:\.\d+)+)", s)
    return m.group(1) if m else util.norm_txt(s)


def chave_fornecedor(cnpj: str, nome: str) -> str:
    return cnpj if cnpj else "NOME:" + util.nucleo_razao(nome)


@dataclass
class Evidencia:
    id: str
    tipo: str            # FORN | NAT | BANCO
    chave: str
    cnpj: str
    nome: str
    conta: int
    fonte: str
    data_ref: str
    arquivo: str
    registrado: str


@dataclass
class Resolucao:
    conta: Optional[int] = None
    origem: str = ""                  # texto curto explicando a regra aplicada
    confianca: str = ""               # ALTA | MEDIA | BAIXA
    alternativas: List[Tuple[int, int]] = field(default_factory=list)  # (conta, ocorrências)


class BaseConhecimento:
    def __init__(self, pasta_base: Path, cnpj_empresa: str):
        if not re.fullmatch(r"\d{14}|\d{11}", cnpj_empresa or ""):
            raise ValueError("CNPJ da empresa inválido para a base de conhecimento")
        self.cnpj_empresa = cnpj_empresa
        self.pasta = Path(pasta_base) / cnpj_empresa
        self.evid: Dict[str, Evidencia] = {}
        self.forn_manual: Dict[str, Tuple[int, str]] = {}
        self.nat_manual: Dict[Tuple[str, str], int] = {}
        self.bancos: Dict[str, dict] = {}
        self.plano: Dict[int, Conta] = {}
        self.extra: Dict[int, Tuple[str, str]] = {}
        self.novas_evidencias = 0
        self.avisos: List[str] = []
        self._agregar_ok = False

    # ------------------------------------------------------------------ persistência
    def carregar(self) -> "BaseConhecimento":
        self.pasta.mkdir(parents=True, exist_ok=True)
        p = self.pasta / ARQ_EVID
        if p.exists():
            linhas, _ = util.ler_csv(p)
            for ln in linhas[1:]:
                if len(ln) < 10 or not ln[0]:
                    continue
                conta = util.codigo_conta(ln[5])
                if conta:
                    self.evid[ln[0]] = Evidencia(ln[0], ln[1], ln[2], ln[3], ln[4], conta, ln[6], ln[7], ln[8], ln[9])
        for i, ln in enumerate(self._ler_opcional(ARQ_FORN_MANUAL, CAB_FORN_MANUAL), start=2):
            doc = util.norm_documento(ln[0])[0] if ln and ln[0].strip() else ""
            conta = util.codigo_conta(ln[2]) if len(ln) > 2 else None
            nome = ln[1].strip() if len(ln) > 1 else ""
            if conta and (doc or nome):
                self.forn_manual[chave_fornecedor(doc, nome)] = (conta, nome)
            elif any(x.strip() for x in ln):
                self.avisos.append(f"{ARQ_FORN_MANUAL} linha {i}: ignorada (CNPJ/nome ou conta inválidos)")
        for i, ln in enumerate(self._ler_opcional(ARQ_NAT_MANUAL, CAB_NAT_MANUAL), start=2):
            conta = util.codigo_conta(ln[2]) if len(ln) > 2 else None
            if ln and ln[0].strip() and conta:
                doc = util.norm_documento(ln[1])[0] if len(ln) > 1 and ln[1].strip() else "*"
                self.nat_manual[(chave_natureza(ln[0]), doc)] = conta
            elif any(x.strip() for x in ln):
                self.avisos.append(f"{ARQ_NAT_MANUAL} linha {i}: ignorada (natureza ou conta inválidas)")
        for ln in self._ler_opcional(ARQ_BANCOS, CAB_BANCOS):
            if ln and ln[0].strip():
                self.bancos[util.norm_txt(ln[0])] = {
                    "nome": ln[0].strip(), "conta": util.codigo_conta(ln[1]) if len(ln) > 1 else None,
                    "direto": (ln[2].strip().upper() == "S") if len(ln) > 2 else False,
                    "origem": (ln[3].strip().upper() if len(ln) > 3 and ln[3].strip() else "MANUAL"),
                    "obs": ln[4] if len(ln) > 4 else ""}
        for ln in self._ler_opcional(ARQ_PLANO, CAB_PLANO):
            cod = util.codigo_conta(ln[0]) if ln else None
            if cod and len(ln) >= 4:
                self.plano[cod] = Conta(cod, ln[1], ln[2], ln[3] == "S", ln[4] if len(ln) > 4 else "BASE")
        for ln in self._ler_opcional(ARQ_EXTRA, CAB_EXTRA):
            cod = util.codigo_conta(ln[0]) if ln else None
            if cod:
                self.extra[cod] = (ln[1] if len(ln) > 1 else "", ln[2] if len(ln) > 2 else "")
        return self

    def _ler_opcional(self, nome: str, cab: List[str]) -> List[List[str]]:
        p = self.pasta / nome
        if not p.exists():
            util.gravar_csv(p, cab, EXEMPLOS.get(nome, []))
            return []
        linhas, _ = util.ler_csv(p)
        return [ln for ln in linhas[1:] if ln and not ln[0].strip().startswith("#")]

    def _backup(self, manter: int = 5) -> None:
        """Cópia das CSVs da base em _backup/<data-hora>/ antes de regravar (mantém as 5 últimas)."""
        import shutil
        arqs = [f for f in self.pasta.glob("*.csv")] + [f for f in self.pasta.glob("config.json")]
        if not arqs:
            return
        destino = self.pasta / "_backup" / dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        destino.mkdir(parents=True, exist_ok=True)
        for f in arqs:
            shutil.copy2(f, destino / f.name)
        for velho in sorted(d for d in (self.pasta / "_backup").iterdir() if d.is_dir())[:-manter]:
            shutil.rmtree(velho, ignore_errors=True)

    def salvar(self) -> None:
        self._backup()
        agora = util.agora_txt()
        util.gravar_csv(self.pasta / ARQ_EVID, CAB_EVID,
                        ([e.id, e.tipo, e.chave, e.cnpj, e.nome, e.conta, e.fonte, e.data_ref, e.arquivo, e.registrado]
                         for e in sorted(self.evid.values(), key=lambda x: (x.tipo, x.chave, x.id))))
        util.gravar_csv(self.pasta / ARQ_BANCOS, CAB_BANCOS,
                        ([b["nome"], b["conta"] or "", "S" if b["direto"] else "N", b["origem"], b.get("obs", "")]
                         for b in sorted(self.bancos.values(), key=lambda x: x["nome"])))
        util.gravar_csv(self.pasta / ARQ_PLANO, CAB_PLANO,
                        ([c.codigo, c.classificacao, c.descricao, "S" if c.analitica else "N", c.origem, agora]
                         for c in sorted(self.plano.values(), key=lambda x: x.classificacao)))
        util.gravar_csv(self.pasta / ARQ_EXTRA, CAB_EXTRA,
                        ([k, v[0], v[1], agora] for k, v in sorted(self.extra.items())))

    # ------------------------------------------------------------------ plano de contas
    def atualizar_plano(self, contas: Dict[int, Conta]) -> None:
        for cod, c in contas.items():
            self.plano[cod] = c
            self.extra.pop(cod, None)

    def registrar_conta_extra(self, codigo: int, descricao: str, origem: str) -> None:
        if codigo and codigo not in self.plano:
            atual = self.extra.get(codigo)
            if not atual or (descricao and not atual[0]):
                self.extra[codigo] = (descricao, origem)

    def existe(self, codigo: Optional[int]) -> bool:
        return bool(codigo) and (codigo in self.plano or codigo in self.extra)

    def descricao(self, codigo: Optional[int]) -> str:
        if not codigo:
            return ""
        if codigo in self.plano:
            return self.plano[codigo].descricao
        if codigo in self.extra:
            return self.extra[codigo][0] or "(conta fora do balancete)"
        return "(CONTA NÃO ENCONTRADA)"

    def classificacao(self, codigo: Optional[int]) -> str:
        c = self.plano.get(codigo or 0)
        return c.classificacao if c else ""

    # ------------------------------------------------------------------ aprendizado
    def aprender(self, tipo: str, id_evid: str, chave: str, cnpj: str, nome: str, conta: Optional[int],
                 fonte: str, data_ref: Optional[dt.date], arquivo: str) -> None:
        if not conta or not chave:
            return
        if id_evid not in self.evid:
            self.novas_evidencias += 1
        elif self.evid[id_evid].conta == conta:
            return
        self.evid[id_evid] = Evidencia(id_evid, tipo, chave, cnpj, nome, conta, fonte,
                                       data_ref.isoformat() if data_ref else "", arquivo, util.agora_txt())
        self._agregar_ok = False

    def _agregar(self):
        if self._agregar_ok:
            return
        self._forn = defaultdict(lambda: defaultdict(lambda: [0, "", set(), ""]))
        self._nat = defaultdict(lambda: defaultdict(lambda: [0, "", set(), ""]))
        self._banco = defaultdict(lambda: defaultdict(lambda: [0, "", set(), ""]))
        alvo = {"FORN": self._forn, "NAT": self._nat, "BANCO": self._banco}
        for e in self.evid.values():
            if e.tipo not in alvo:
                continue
            if e.tipo == "NAT":
                chaves = [(e.chave, e.cnpj or "*"), (e.chave, "*")] if e.cnpj else [(e.chave, "*")]
            else:
                chaves = [e.chave]
            for k in chaves:
                reg = alvo[e.tipo][k][e.conta]
                reg[0] += 1
                reg[1] = max(reg[1], e.data_ref)
                reg[2].add(e.fonte)
                reg[3] = reg[3] or e.nome
        self._agregar_ok = True

    @staticmethod
    def _escolher(regs: Dict[int, list]) -> Tuple[int, List[Tuple[int, int]]]:
        """Maior número de ocorrências; empate -> evidência mais recente."""
        ordem = sorted(regs.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True)
        return ordem[0][0], [(c, r[0]) for c, r in ordem]

    # ------------------------------------------------------------------ resolução
    def resolver_fornecedor(self, cnpj: str, nome: str, apelido: str = "") -> Resolucao:
        self._agregar()
        for k in ([cnpj] if cnpj else []) + ["NOME:" + util.nucleo_razao(nome)]:
            if k in self.forn_manual:
                return Resolucao(self.forn_manual[k][0], "De-Para manual de fornecedores", "ALTA")
        if cnpj and cnpj in self._forn:
            conta, alts = self._escolher(self._forn[cnpj])
            fontes = ", ".join(sorted(self._forn[cnpj][conta][2]))
            conf = "ALTA" if len(alts) == 1 else "MEDIA"
            return Resolucao(conta, f"Aprendido por CNPJ ({fontes}; {alts[0][1]} ocorr.)", conf, alts)
        k = "NOME:" + util.nucleo_razao(nome)
        if not cnpj and k in self._forn:
            conta, alts = self._escolher(self._forn[k])
            return Resolucao(conta, "Aprendido pelo nome (fornecedor sem CNPJ)", "MEDIA", alts)
        # Busca no plano: contas analíticas do grupo de fornecedores
        melhor: List[Tuple[float, int]] = []
        for c in self.contas_fornecedores():
            s = max(util.similaridade_razao(nome, c.descricao),
                    util.similaridade_razao(apelido, c.descricao) if apelido else 0.0)
            if s >= 0.85:
                melhor.append((s, c.codigo))
        if melhor:
            melhor.sort(reverse=True)
            s, cod = melhor[0]
            empate = len(melhor) > 1 and melhor[1][0] >= s - 0.01
            if s >= 0.96 and not empate:
                # 1º uso do fornecedor: conta achada pelo nome, ainda sem histórico validado -> revisar uma vez
                return Resolucao(cod, f"Fornecedor sem histórico: conta localizada pelo nome no plano ({s:.0%})", "MEDIA")
            return Resolucao(cod, f"Nome semelhante no plano ({s:.0%}){' - EMPATE entre contas' if empate else ''}",
                             "BAIXA", [(c, 0) for _s, c in melhor[:3]])
        return Resolucao()

    def resolver_natureza(self, natureza: str, cnpj: str) -> Resolucao:
        self._agregar()
        ch = chave_natureza(natureza)
        if not ch:
            return Resolucao()
        for k in ((ch, cnpj), (ch, "*")):
            if k[1] and k in self.nat_manual:
                return Resolucao(self.nat_manual[k], "De-Para manual de naturezas", "ALTA")
        if cnpj and (ch, cnpj) in self._nat:
            conta, alts = self._escolher(self._nat[(ch, cnpj)])
            conf = "ALTA" if len(alts) == 1 else "MEDIA"
            return Resolucao(conta, f"Aprendido por Natureza + fornecedor ({alts[0][1]} ocorr.)", conf, alts)
        if (ch, "*") in self._nat:
            conta, alts = self._escolher(self._nat[(ch, "*")])
            total = sum(n for _c, n in alts)
            dom = alts[0][1] / total
            if dom == 1 and total >= 2 or (dom >= 0.9 and total >= 10):
                conf = "ALTA"
            elif dom == 1:
                conf = "MEDIA"  # natureza vista uma única vez
            else:
                conf = "BAIXA"
            txt = f"Aprendido por Natureza ({alts[0][1]}/{total} ocorr.)"
            if conf == "BAIXA":
                txt += " - natureza AMBÍGUA, depende do fornecedor"
            elif conf == "MEDIA":
                txt += " - natureza com uma única ocorrência validada"
            return Resolucao(conta, txt, conf, alts)
        # Sugestão por semelhança de descrição (natureza x conta de custo/despesa)
        desc_nat = re.sub(r"^\s*[\d.]+\s*-\s*", "", str(natureza))
        melhor = sorted(((util.similaridade_descricao(desc_nat, c.descricao), c.codigo)
                         for c in self.contas_resultado()), reverse=True)[:3]
        if melhor and melhor[0][0] >= 0.75:
            return Resolucao(melhor[0][1], f"Sugestão por semelhança de descrição ({melhor[0][0]:.0%})", "BAIXA",
                             [(c, 0) for _s, c in melhor])
        return Resolucao()

    def resolver_banco(self, banco_erp: str) -> Optional[dict]:
        return self.bancos.get(util.norm_txt(banco_erp))

    # ------------------------------------------------------------------ grupos do plano
    def _prefixo_grupo(self, termo: str, raiz: str) -> List[str]:
        return [c.classificacao for c in self.plano.values()
                if not c.analitica and c.classificacao.startswith(raiz) and termo in util.norm_txt(c.descricao)]

    def contas_fornecedores(self) -> List[Conta]:
        pref = self._prefixo_grupo("FORNECEDOR", "2") or ["2.1.3"]
        return [c for c in self.plano.values() if c.analitica and any(c.classificacao.startswith(p + ".") for p in pref)]

    def contas_resultado(self) -> List[Conta]:
        return [c for c in self.plano.values() if c.analitica and c.classificacao[:1] in ("3", "5")]

    def contas_bancos(self) -> List[Conta]:
        pref = self._prefixo_grupo("BANCOS", "1.1") or ["1.1.1"]
        return [c for c in self.plano.values() if c.analitica and any(c.classificacao.startswith(p + ".") for p in pref)]

    def eh_fornecedor(self, codigo: Optional[int]) -> bool:
        return any(c.codigo == codigo for c in self.contas_fornecedores())

    def eh_banco(self, codigo: Optional[int]) -> bool:
        return any(c.codigo == codigo for c in self.contas_bancos())

    # ------------------------------------------------------------------ bancos
    def mapear_bancos(self, nomes_erp: Iterable[str]) -> None:
        """Garante uma linha em bancos.csv para cada banco do ERP (sugestão AUTO, editável)."""
        self._agregar()
        bancos_plano = self.contas_bancos()
        for nome in sorted({n for n in nomes_erp if n}):
            k = util.norm_txt(nome)
            atual = self.bancos.get(k)
            if atual and atual["origem"] == "MANUAL":
                continue
            conta, obs = None, ""
            if k in self._banco:  # evidência de pagamentos já contabilizados
                conta, alts = self._escolher(self._banco[k])
                obs = f"aprendido em {alts[0][1]} pagamento(s) contabilizado(s)"
            else:
                termo = k
                for ali, alvo in ALIAS_BANCOS.items():
                    if termo == ali or termo.startswith(ali + " "):
                        termo = alvo + termo[len(ali):]
                        break
                genericos = {"BANCO", "DE", "DO", "DA", "S", "A", "SA"}
                t_erp = set(termo.split()) - genericos
                cand = []
                for c in bancos_plano:
                    t_pl = set(util.norm_txt(c.descricao).split()) - genericos
                    if t_pl and t_pl <= t_erp:
                        cand.append((len(t_pl), -len(c.descricao), c.codigo))
                if cand:
                    cand.sort(reverse=True)
                    conta, obs = cand[0][2], "sugerido pelo nome do banco - CONFIRA"
            direto = atual["direto"] if atual else False
            self.bancos[k] = {"nome": nome, "conta": conta, "direto": direto, "origem": "AUTO", "obs": obs}

    def marcar_credito_direto(self, banco_erp: str, direto: bool, obs: str) -> None:
        k = util.norm_txt(banco_erp)
        if k in self.bancos and self.bancos[k]["origem"] != "MANUAL":
            self.bancos[k]["direto"] = direto
            if obs:
                self.bancos[k]["obs"] = obs

    # ------------------------------------------------------------------ visões para relatório
    def visao_fornecedores(self) -> List[list]:
        self._agregar()
        out = []
        for k, regs in sorted(self._forn.items()):
            conta, alts = self._escolher(regs)
            out.append([k if not k.startswith("NOME:") else "", regs[conta][3], conta, self.descricao(conta),
                        regs[conta][0], "; ".join(sorted(regs[conta][2])), regs[conta][1],
                        ", ".join(f"{c} ({n})" for c, n in alts[1:])])
        for k, (conta, nome) in sorted(self.forn_manual.items()):
            out.append([k if not k.startswith("NOME:") else "", nome or k[5:], conta, self.descricao(conta),
                        "", "MANUAL", "", ""])
        return out

    def visao_naturezas(self) -> List[list]:
        self._agregar()
        out = []
        for (ch, cnpj), regs in sorted(self._nat.items()):
            conta, alts = self._escolher(regs)
            out.append([ch, regs[conta][3], "" if cnpj == "*" else cnpj, conta, self.descricao(conta), regs[conta][0],
                        "; ".join(sorted(regs[conta][2])), ", ".join(f"{c} ({n})" for c, n in alts[1:])])
        for (ch, cnpj), conta in sorted(self.nat_manual.items()):
            out.append([ch, "", "" if cnpj == "*" else cnpj, conta, self.descricao(conta), "", "MANUAL", ""])
        return out
