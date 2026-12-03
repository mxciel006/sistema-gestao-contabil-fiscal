"""NF de Serviços e Faturas -> lançamentos no ERP (Dep. Contábil), 26/11/2026.

Decisões do usuário (26/11/2026): PDFs nativos e escaneados (pypdf + OCR Tesseract) e XML da NFS-e; partida como na
Empresa Demo (D conta de despesa, C conta própria do fornecedor no Passivo); retenções separadas (D despesa pelo bruto,
C fornecedor pelo líquido, C ISS/IRRF/INSS/PIS/COFINS/CSLL a recolher, contas padrão por empresa); data do lançamento
= emissão, competência = mês da emissão; histórico: código padrão por empresa (opcional) + complemento
"NF nº - fornecedor - descrição"; filial/CC em branco; lote em rascunho por empresa+competência; aviso de NF já
exportada (mesmo CNPJ + número); PDFs guardados (pequenos, em dados_sistema/nf/<lote>); só o Contábil usa.
Vínculo por CNPJ do fornecedor (conta de despesa e de fornecedor) aprendido SÓ na exportação (dado validado).
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import re
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from despesas_auto import util
from despesas_auto.leitores import Conta

from . import db, lucros, nf_extrator

RET = nf_extrator.RETENCOES
ROTULO_RET = {"iss": "ISS", "irrf": "IRRF", "inss": "INSS", "pis": "PIS", "cofins": "COFINS", "csll": "CSLL"}
CONTAS_NF = {**{f"conta_{k}": f"{ROTULO_RET[k]} retido a recolher" for k in RET},
             "historico": "Código do histórico padrão"}
EXTENSOES = {".pdf", ".xml"}


class ErroNF(Exception):
    def __init__(self, erros):
        self.erros = [erros] if isinstance(erros, str) else list(erros)
        super().__init__("; ".join(self.erros))


# ------------------------------------------------------------------------------------------------ plano / contas
def garantir_plano(con: sqlite3.Connection, empresa: str, pasta_base: Path, quem: str) -> bool:
    """Se a empresa não tem plano carregado mas tem a base do Despesas (plano_contas.csv), usa essa base."""
    if lucros.plano_info(con, empresa):
        return True
    arq = Path(pasta_base) / empresa / "plano_contas.csv"
    if not arq.exists():
        return False
    contas = {}
    with arq.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f, delimiter=";"):
            cod = util.codigo_conta(r.get("CODIGO"))
            if cod:
                contas[cod] = Conta(cod, r.get("CLASSIFICACAO", ""), r.get("DESCRICAO", ""),
                                    (r.get("ANALITICA") or "S") == "S", "BASE")
    if contas:
        lucros.carregar_plano(con, empresa, contas, "base do Despesas (plano_contas.csv)", quem)
        return True
    return False


def contas_analiticas(con: sqlite3.Connection, empresa: str) -> list:
    return con.execute("SELECT codigo, classificacao, descricao FROM planos_contas WHERE empresa = ? AND analitica = 1 "
                       "ORDER BY classificacao", (empresa,)).fetchall()


def contas_padrao(con: sqlite3.Connection, empresa: str) -> Dict[str, str]:
    r = con.execute("SELECT * FROM nf_contas WHERE empresa = ?", (empresa,)).fetchone()
    return {k: (r[k] or "") if r else "" for k in CONTAS_NF}


def versao_contas(con: sqlite3.Connection, empresa: str) -> int:
    r = con.execute("SELECT versao FROM nf_contas WHERE empresa = ?", (empresa,)).fetchone()
    return r["versao"] if r else -1   # -1 = a empresa ainda não tem contas gravadas


def salvar_contas(con: sqlite3.Connection, empresa: str, campos, quem: str, agora=None) -> None:
    """Contas da EMPRESA (estruturais, valem para todos os lotes dela). Com 'versao_contas' no formulário, recusa
    gravar se um colega alterou as contas depois que a tela foi aberta (trabalho simultâneo, 02/12/2026)."""
    novos, erros = {}, []
    for k, rot in CONTAS_NF.items():
        bruto = (campos.get(k) or "").strip()
        v = lucros.codigo(bruto)
        if bruto and not v:
            erros.append(f"{rot}: use o código numérico do ERP.")
        elif v and k != "historico":
            m = lucros.checar_conta(con, empresa, v)
            if m:
                erros.append(f"{rot}: {m}")
        novos[k] = v
    if erros:
        raise ErroNF(erros)
    vista = str(campos.get("versao_contas") or "").strip()
    if vista.lstrip("-").isdigit() and int(vista) != versao_contas(con, empresa):
        atual = con.execute("SELECT atualizado_por, atualizado_em FROM nf_contas WHERE empresa = ?", (empresa,)).fetchone()
        if contas_padrao(con, empresa) != novos:
            raise ErroNF([f"As contas desta empresa foram alteradas por {atual['atualizado_por'] if atual else 'outra pessoa'}"
                          f"{' em ' + atual['atualizado_em'][:16].replace('T', ' ') if atual and atual['atualizado_em'] else ''}"
                          " depois que você abriu a tela. Nada foi gravado: confira os valores atuais e salve de novo."])
        return   # mesmos valores que o colega gravou: nada a fazer
    cols = list(CONTAS_NF)
    con.execute(f"INSERT INTO nf_contas (empresa, {', '.join(cols)}, atualizado_em, atualizado_por) VALUES "
                f"(?, {', '.join('?' * len(cols))}, ?, ?) ON CONFLICT(empresa) DO UPDATE SET "
                + ", ".join(f"{c} = excluded.{c}" for c in cols + ["atualizado_em", "atualizado_por"]),
                (empresa, *[novos[c] for c in cols], db.agora_txt(agora), quem))


# ------------------------------------------------------------------------------------------------ lotes
def abrir_lote(con: sqlite3.Connection, empresa: str, comp: str, quem: str, agora=None) -> int:
    """Rascunho por empresa + competência: reaproveita o aberto, senão cria."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", comp or ""):
        raise ErroNF("Competência inválida.")
    if con.execute("SELECT 1 FROM empresas WHERE cnpj = ? AND ativa = 1", (empresa,)).fetchone() is None:
        raise ErroNF("Escolha uma empresa ativa.")
    r = con.execute("SELECT id FROM nf_lotes WHERE empresa = ? AND competencia = ? AND situacao = 'RASCUNHO' "
                    "ORDER BY id DESC LIMIT 1", (empresa, comp)).fetchone()
    if r:
        return r["id"]
    agora_txt = db.agora_txt(agora)
    return con.execute("INSERT INTO nf_lotes (empresa, competencia, situacao, criado_em, criado_por, atualizado_em) "
                       "VALUES (?, ?, 'RASCUNHO', ?, ?, ?)", (empresa, comp, agora_txt, quem, agora_txt)).lastrowid


def lotes(con: sqlite3.Connection, limite: int = 40, usuario_id=None) -> list:
    """Lotes recentes; com usuario_id, só os das empresas que estão com ele na carteira do Contábil."""
    filtro, args = "WHERE e.ativa = 1 ", []   # empresa desativada sai da lista (02/12/2026)
    if usuario_id is not None:
        filtro += ("AND EXISTS (SELECT 1 FROM carteira k WHERE k.empresa = l.empresa AND k.departamento = 'CONTABIL' "
                   "AND k.usuario_id = ?) ")
        args.append(usuario_id)
    return con.execute(
        "SELECT l.*, COALESCE(NULLIF(e.apelido, ''), e.nome) empresa_nome, "
        "(SELECT COUNT(*) FROM nf_linhas x WHERE x.lote_id = l.id AND x.excluida = 0) qtd, "
        "(SELECT COALESCE(SUM(bruto), 0) FROM nf_linhas x WHERE x.lote_id = l.id AND x.excluida = 0) total "
        f"FROM nf_lotes l JOIN empresas e ON e.cnpj = l.empresa {filtro}ORDER BY l.id DESC LIMIT ?",
        (*args, limite)).fetchall()


def lote(con: sqlite3.Connection, lid: int):
    return con.execute("SELECT l.*, COALESCE(NULLIF(e.apelido, ''), e.nome) empresa_nome, e.nome razao "
                       "FROM nf_lotes l JOIN empresas e ON e.cnpj = l.empresa WHERE l.id = ?", (lid,)).fetchone()


def linhas(con: sqlite3.Connection, lid: int) -> list:
    return con.execute("SELECT * FROM nf_linhas WHERE lote_id = ? AND excluida = 0 ORDER BY id", (lid,)).fetchall()


def adicionar_arquivos(con: sqlite3.Connection, lid: int, arquivos, pasta: Path, quem: str, agora=None) -> Dict:
    """Guarda os arquivos (pdf/xml) e põe na fila de leitura. Repetidos no mesmo lote (mesmo SHA-256) são pulados."""
    pasta = Path(pasta) / str(lid)
    pasta.mkdir(parents=True, exist_ok=True)
    novos = repetidos = recusados = 0
    for nome, conteudo in arquivos:
        ext = Path(nome).suffix.lower()
        if ext not in EXTENSOES or not conteudo:
            recusados += 1
            continue
        sha = hashlib.sha256(conteudo).hexdigest()
        if con.execute("SELECT 1 FROM nf_linhas WHERE lote_id = ? AND arquivo_sha = ?", (lid, sha)).fetchone():
            repetidos += 1
            continue
        seguro = re.sub(r"[^\w.\- ]", "_", Path(nome).name)[:120]
        lin = con.execute("INSERT INTO nf_linhas (lote_id, arquivo_nome, arquivo_sha, origem, proc, criado_em, "
                          "criado_por) VALUES (?, ?, ?, ?, 'FILA', ?, ?)",
                          (lid, seguro, sha, "XML" if ext == ".xml" else "PDF", db.agora_txt(agora), quem)).lastrowid
        (pasta / f"{lin}{ext}").write_bytes(conteudo)
        novos += 1
    return {"novos": novos, "repetidos": repetidos, "recusados": recusados}


def linha_manual(con: sqlite3.Connection, lid: int, quem: str, agora=None) -> int:
    return con.execute("INSERT INTO nf_linhas (lote_id, origem, proc, criado_em, criado_por) "
                       "VALUES (?, 'MANUAL', 'PRONTA', ?, ?)", (lid, db.agora_txt(agora), quem)).lastrowid


# ------------------------------------------------------------------------------------------------ sugestões
def _grupo_fornecedores(con, empresa: str) -> List[str]:
    """Classificações sintéticas de 'FORNECEDORES' no Passivo (2.x)."""
    return [r["classificacao"] for r in con.execute(
        "SELECT classificacao FROM planos_contas WHERE empresa = ? AND analitica = 0 AND classificacao LIKE '2%' "
        "AND UPPER(descricao) LIKE '%FORNECEDOR%'", (empresa,))]


def nome_busca(fornecedor: str) -> str:
    """Nome do prestador só com a razão social, para a busca (27/11/2026): sem o CNPJ/CPF ou a raiz numérica que
    o MEI traz na frente ("12.345.678 FULANO DE TAL" -> "FULANO DE TAL"), sem documentos no meio ou no
    fim e sem caracteres especiais. O nome exibido na grade não muda."""
    s = re.sub(r"\d[\d.\-/ ]{5,}\d", " ", fornecedor or "")       # CNPJ/CPF completos ou parciais
    s = re.sub(r"^[\W\d_]+", "", s)                                 # sobra numérica/pontuação no início
    s = re.sub(r"[^\w\s&]", " ", s)
    return re.sub(r"\s+", " ", s).strip(" -").upper()


def _base_despesas(pasta_base: Path, empresa: str):
    if not (Path(pasta_base) / empresa / "plano_contas.csv").exists():
        return None
    try:
        from despesas_auto.base_conhecimento import BaseConhecimento
        return BaseConhecimento(Path(pasta_base), empresa).carregar()
    except Exception:   # base inconsistente não impede a leitura
        return None


def _fornecedor_pelo_nome(con, empresa: str, nome: str, base) -> Optional[tuple]:
    """(conta, origem, com_historico) pelo nome sanitizado: base do Despesas (De-Para manual / aprendido pelo nome =
    com histórico) > plano (grupo Fornecedores, nome único e bem parecido = sem histórico)."""
    if not nome:
        return None
    if base is not None:
        r = base.resolver_fornecedor("", nome)
        if r.conta and r.confianca in ("ALTA", "MEDIA"):
            return str(r.conta), r.origem, ("manual" in r.origem or "Aprendido" in r.origem)
    grupos = _grupo_fornecedores(con, empresa)
    notas = sorted(((util.similaridade_razao(nome, c["descricao"]), c["codigo"]) for c in contas_analiticas(con, empresa)
                    if any(c["classificacao"].startswith(g + ".") for g in grupos)), reverse=True)
    if notas and notas[0][0] >= 0.9 and not (len(notas) > 1 and notas[1][0] >= notas[0][0] - 0.01):
        return notas[0][1], f"nome no plano ({notas[0][0]:.0%})", False
    return None


def _credito_documental(con, empresa: str, documento: str, fornecedor: str) -> Dict:
    """Fallback conservador: documento no plano ou contrapartida única no Razão.

    Só considera contas analíticas dentro do grupo Fornecedores do Passivo.
    No Razão, exige débito de resultado e documento ou nome completo no histórico.
    """
    grupos = _grupo_fornecedores(con, empresa)
    plano = {c["codigo"]: c for c in contas_analiticas(con, empresa)}
    fornecedores = {cod for cod, c in plano.items()
                    if any(c["classificacao"].startswith(g + ".") for g in grupos)}
    if not fornecedores:
        return {}
    doc = re.sub(r"\D", "", documento or "")
    if len(doc) not in (11, 14):
        doc = ""
    por_doc = {cod for cod in fornecedores if doc and any(
        re.sub(r"\D", "", trecho) == doc
        for trecho in re.findall(r"\d[\d.\-/ ]*\d", plano[cod]["descricao"]))}
    if len(por_doc) == 1:
        return {"conta_credito": por_doc.pop(), "sugestao": "fornecedor pelo CNPJ/CPF na descrição do plano"}
    if por_doc:
        return {}  # documento em mais de uma conta: revisão manual
    nome = util.norm_txt(nome_busca(fornecedor))
    significativo = [p for p in util.nucleo_razao(nome).split() if len(p) >= 3]
    candidatos = set()
    for r in con.execute("SELECT credito, debito, historico FROM lancamentos_contabeis WHERE cnpj = ? "
                         "AND credito IS NOT NULL AND debito IS NOT NULL", (empresa,)):
        credito, debito = str(r["credito"]), str(r["debito"])
        if credito not in fornecedores or debito not in plano or not _e_resultado(plano[debito]["classificacao"]):
            continue
        historico = r["historico"] or ""
        documento_confere = doc and any(re.sub(r"\D", "", trecho) == doc
                                        for trecho in re.findall(r"\d[\d.\-/ ]*\d", historico))
        nome_confere = len(significativo) >= 2 and re.search(
            r"(?<!\w)" + re.escape(nome) + r"(?!\w)", util.norm_txt(historico))
        if documento_confere or nome_confere:
            candidatos.add(credito)
    if len(candidatos) == 1:
        return {"conta_credito": candidatos.pop(),
                "sugestao": "Razão: crédito único de fornecedor, validado no plano, pelo documento/nome no histórico"}
    return {}


def sugerir(con: sqlite3.Connection, empresa: str, documento: str, fornecedor: str, pasta_base: Path) -> Dict:
    """Contas sugeridas (regra de 27/11/2026):
    1. vínculo validado da própria grade (exportação anterior com este CNPJ) — decisão da equipe, vale primeiro;
    2. conta do fornecedor pelo NOME sanitizado (sem o CNPJ/CPF do MEI na frente) com histórico (De-Para manual
       ou aprendido); 3. pelo CNPJ/CPF com histórico; 4. por último, nome só parecido com uma conta do plano.
    Sem vínculo, consulta também documento no plano ou crédito único do Razão,
    sempre em conta analítica de Fornecedores do Passivo validada no plano.
    Se o nome e o documento apontarem contas diferentes, a sugestão avisa para conferir.
    Conta débito: a contrapartida de despesa/custo mais usada no Razão para essa conta de fornecedor (ou, sem
    conta, para lançamentos com o nome no histórico)."""
    out = {"conta_debito": "", "conta_credito": "", "sugestao": "", "sugestao_debito": "", "conferir": []}
    if documento:
        v = con.execute("SELECT * FROM nf_vinculos WHERE empresa = ? AND documento = ?", (empresa, documento)).fetchone()
        if v:
            out.update(conta_debito=v["conta_debito"] or "", conta_credito=v["conta_credito"] or "",
                       sugestao=f"vínculo do CNPJ ({v['usos']} uso(s))",
                       sugestao_debito=f"vínculo do CNPJ ({v['usos']} uso(s))" if v["conta_debito"] else "")
            if not out["conta_debito"]:
                out.update(_debito_razao(con, empresa, out["conta_credito"], fornecedor))
            return out
    base = _base_despesas(pasta_base, empresa)
    nome = nome_busca(fornecedor)
    pelo_nome = _fornecedor_pelo_nome(con, empresa, nome, base)
    pelo_doc = None
    if documento and base is not None:
        r = base.resolver_fornecedor(documento, "")
        if r.conta:
            pelo_doc = (str(r.conta), r.origem)
    # o nome vem antes do documento; mas um nome que só "parece" com uma conta do plano (sem nenhum lançamento)
    # não passa à frente do CNPJ com lançamentos contabilizados (ex.: cartão benefício = 943 na base de demonstração)
    if pelo_nome and (pelo_nome[2] or not pelo_doc):
        out.update(conta_credito=pelo_nome[0], sugestao=f"fornecedor pelo nome: {pelo_nome[1]}")
        if pelo_doc and pelo_doc[0] != pelo_nome[0]:
            out["sugestao"] += f" — ATENÇÃO: pelo CNPJ/CPF seria a conta {pelo_doc[0]}"
            out["conferir"].append("conta do fornecedor (nome e CNPJ divergem)")
    elif pelo_doc:
        out.update(conta_credito=pelo_doc[0], sugestao=f"fornecedor pelo CNPJ/CPF: {pelo_doc[1]}")
        if pelo_nome and pelo_nome[0] != pelo_doc[0]:
            out["sugestao"] += f" (pelo nome, sem histórico, seria a conta {pelo_nome[0]})"
    if not out["conta_credito"]:
        out.update(_credito_documental(con, empresa, documento, fornecedor))
    out.update(_debito_razao(con, empresa, out["conta_credito"], fornecedor))
    return out


def _e_resultado(classificacao: str) -> bool:
    """Despesa/custo: contas de resultado (grupos 3 em diante; no plano da Empresa Demo, 3 = despesas e 5 = custos)."""
    return bool(classificacao) and classificacao[:1].isdigit() and classificacao[:1] >= "3"


def _debito_razao(con, empresa: str, conta_credito: str, fornecedor: str) -> Dict:
    """Conta de despesa sugerida pelo Razão (lancamentos_contabeis): a contrapartida a débito, de resultado, mais
    frequente nos últimos 12 meses do Razão; empate = a mais recente. Com conta do fornecedor, olha os lançamentos
    que creditaram essa conta; sem ela, os lançamentos com o nome do prestador no histórico."""
    plano = {r["codigo"]: r["classificacao"] for r in con.execute(
        "SELECT codigo, classificacao FROM planos_contas WHERE empresa = ? AND analitica = 1", (empresa,))}
    if conta_credito:
        rows = con.execute("SELECT data, debito FROM lancamentos_contabeis WHERE cnpj = ? AND credito = ? "
                           "AND debito IS NOT NULL AND debito <> 0", (empresa, conta_credito)).fetchall()
        fonte = f"Razão: despesa lançada contra a conta {conta_credito}"
    else:
        nome = nome_busca(fornecedor)
        palavras = [p for p in util.nucleo_razao(nome).split() if len(p) >= 3][:3]
        if len(palavras) < 2:
            return {}
        rows = [r for r in con.execute(
            "SELECT data, debito, historico FROM lancamentos_contabeis WHERE cnpj = ? AND debito IS NOT NULL AND "
            "debito <> 0 AND historico LIKE ?", (empresa, f"%{palavras[0]}%"))
            if all(p in util.norm_txt(r["historico"] or "") for p in palavras)]
        fonte = "Razão: lançamentos com o nome do prestador no histórico"
    rows = [r for r in rows if not plano or _e_resultado(plano.get(str(r["debito"]), ""))]
    if not rows:
        return {}
    ultima = max(r["data"] for r in rows)
    corte = (dt.date.fromisoformat(ultima) - dt.timedelta(days=365)).isoformat()
    recentes = [r for r in rows if r["data"] >= corte] or rows
    contagem: Dict[str, list] = {}
    for r in recentes:
        c = contagem.setdefault(str(r["debito"]), [0, ""])
        c[0] += 1
        c[1] = max(c[1], r["data"])
    ordem = sorted(contagem.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True)
    conta, (n, _d) = ordem[0]
    txt = f"{fonte} ({n} de {len(recentes)} lanç. em 12 meses)"
    if len(ordem) > 1:
        txt += "; também usadas: " + ", ".join(f"{c} ({v[0]})" for c, v in ordem[1:4])
    return {"conta_debito": conta, "sugestao_debito": txt}


def complemento(numero: str, fornecedor: str, descricao: str) -> str:
    partes = [f"NF {numero}" if numero else "NF", fornecedor, descricao]
    return lucros.limpar_complemento(" - ".join(p for p in partes if p))[:200]


# ------------------------------------------------------------------------------------------------ leitura (fila)
N_LEITORES = 2   # leitores em paralelo (02/12/2026): duas pessoas lendo PDFs não esperam uma pela outra


class Leitor:
    """Threads leem a fila (OCR pode levar segundos por página) sem prender as requisições do servidor.

    Fila JUSTA (02/12/2026): a próxima linha é a do lote com menos leituras em andamento e, no empate, a do lote
    atendido há mais tempo (revezamento entre lotes); um lote de 80 PDFs não segura o de outra pessoa."""

    def __init__(self, caminho_db: Path, pasta_arquivos: Path, pasta_base: Path):
        self.caminho_db, self.pasta, self.pasta_base = caminho_db, Path(pasta_arquivos), Path(pasta_base)
        self._evento = threading.Event()
        self._trava = threading.Lock()
        self._threads: List[threading.Thread] = []
        self._servido: Dict[int, int] = {}   # lote -> ordem em que foi atendido por último (revezamento)
        self._vez = 0

    def iniciar(self) -> None:
        con = db.conectar(self.caminho_db)
        try:
            con.execute("UPDATE nf_linhas SET proc = 'FILA' WHERE proc = 'PROCESSANDO'")   # caiu no meio: refaz
        finally:
            con.close()
        self.acordar()

    def acordar(self) -> None:
        with self._trava:
            self._threads = [th for th in self._threads if th.is_alive()]
            while len(self._threads) < N_LEITORES:
                th = threading.Thread(target=self._rodar, name=f"leitor-nf-{len(self._threads) + 1}", daemon=True)
                th.start()
                self._threads.append(th)
        self._evento.set()

    def processar_fila(self) -> int:
        """Lê tudo o que está na fila (síncrono; usado pela thread e pelos testes)."""
        feitos = 0
        while True:
            con = db.conectar(self.caminho_db)
            try:
                r = self._proxima(con)
                if r is None:
                    return feitos
                pego = con.execute("UPDATE nf_linhas SET proc = 'PROCESSANDO' WHERE id = ? AND proc = 'FILA'",
                                   (r["id"],)).rowcount          # outra thread pode ter pego antes
                if pego:
                    self._ler(con, r)
                feitos += 1
            finally:
                con.close()

    def _proxima(self, con):
        """Próxima linha da fila justa: lote com menos leituras em andamento; empate = lote servido há mais tempo."""
        lotes_fila = con.execute(
            "SELECT lote_id, MIN(CASE WHEN proc = 'FILA' THEN id END) id, SUM(proc = 'PROCESSANDO') andando "
            "FROM nf_linhas WHERE proc IN ('FILA', 'PROCESSANDO') GROUP BY lote_id HAVING SUM(proc = 'FILA') > 0"
        ).fetchall()
        if not lotes_fila:
            return None
        with self._trava:
            esc = min(lotes_fila, key=lambda x: (x["andando"], self._servido.get(x["lote_id"], 0), x["id"]))
            self._vez += 1
            self._servido[esc["lote_id"]] = self._vez
        return con.execute("SELECT x.*, l.empresa, e.nome razao FROM nf_linhas x JOIN nf_lotes l ON l.id = x.lote_id "
                           "JOIN empresas e ON e.cnpj = l.empresa WHERE x.id = ?", (esc["id"],)).fetchone()

    def _ler(self, con, r) -> None:
        arq = self.pasta / str(r["lote_id"]) / f"{r['id']}{Path(r['arquivo_nome']).suffix.lower()}"
        try:
            e = nf_extrator.extrair_arquivo(arq, r["empresa"], r["razao"])
        except Exception as exc:   # PDF corrompido, OCR ausente etc.: a linha fica com o erro, o resto segue
            con.execute("UPDATE nf_linhas SET proc = 'ERRO', erro = ? WHERE id = ?", (str(exc)[:300], r["id"]))
            return
        s = sugerir(con, r["empresa"], e.documento, e.fornecedor, self.pasta_base)
        conferir = set(e.conferir) | set(s["conferir"]) | ({"leitura por OCR"} if e.origem == "OCR" else set())
        con.execute(
            "UPDATE nf_linhas SET proc = 'PRONTA', erro = NULL, origem = ?, fornecedor = ?, documento = ?, numero = ?, "
            "emissao = ?, bruto = ?, liquido_doc = ?, bruto_liquido = ?, " + ", ".join(f"{k} = ?" for k in RET) +
            ", descricao = ?, conta_debito = ?, conta_credito = ?, sugestao = ?, sugestao_debito = ?, complemento = ?, "
            "conferir = ?, texto = ? WHERE id = ?",
            (e.origem, e.fornecedor, e.documento, e.numero, e.emissao.isoformat() if e.emissao else None, e.bruto,
             e.liquido, 1 if e.bruto_do_liquido else 0, *[e.retencoes[k] for k in RET], e.descricao,
             s["conta_debito"], s["conta_credito"], s["sugestao"], s["sugestao_debito"],
             complemento(e.numero, e.fornecedor, e.descricao), ",".join(sorted(conferir)), e.texto[:20000], r["id"]))
        # XML e PDF da mesma NF no lote: fica o XML (mais confiável)
        if e.documento and e.numero:
            outras = con.execute("SELECT id, origem FROM nf_linhas WHERE lote_id = ? AND id <> ? AND excluida = 0 AND "
                                 "documento = ? AND numero = ? AND proc = 'PRONTA'",
                                 (r["lote_id"], r["id"], e.documento, e.numero)).fetchall()
            for o in outras:
                fica_xml = e.origem == "XML"
                perde = o["id"] if fica_xml or o["origem"] != "XML" else r["id"]
                if e.origem != "XML" and o["origem"] != "XML":
                    continue          # dois PDFs iguais: só avisa (status), a pessoa decide
                con.execute("UPDATE nf_linhas SET excluida = 1, erro = 'mesma NF do XML' WHERE id = ?", (perde,))

    def _rodar(self) -> None:
        while True:
            self._evento.wait(timeout=30)
            self._evento.clear()
            try:
                self.processar_fila()
            except Exception:      # nunca derruba a thread; a próxima chamada tenta de novo
                pass


# ------------------------------------------------------------------------------------------------ grade
CAMPOS_GRADE = ("emissao", "numero", "fornecedor", "documento", "bruto", *RET, "conta_debito", "conta_credito",
                "complemento")


def _grade_do_form(form, lid_linha: int) -> tuple:
    """Valores da grade enviados para uma linha, já normalizados como são gravados."""
    v = {k: (form.get(f"{k}_{lid_linha}") or "").strip() for k in CAMPOS_GRADE}
    emissao = v["emissao"] or None
    if emissao:
        try:
            dt.date.fromisoformat(emissao)
        except ValueError:
            emissao = None
    valores = {}
    for k in ("bruto", *RET):
        try:
            valores[k] = lucros.centavos(v[k]) if v[k] else 0
        except lucros.ErroLucros:
            valores[k] = 0
    return (emissao, v["numero"][:20], v["fornecedor"][:120], util.so_digitos(v["documento"]), valores["bruto"],
            *[valores[k] for k in RET], lucros.codigo(v["conta_debito"]), lucros.codigo(v["conta_credito"]),
            lucros.limpar_complemento(v["complemento"])[:200])


def _grade_do_banco(r) -> tuple:
    return (r["emissao"] or None, r["numero"] or "", r["fornecedor"] or "", r["documento"] or "", r["bruto"] or 0,
            *[r[k] or 0 for k in RET], r["conta_debito"] or "", r["conta_credito"] or "", r["complemento"] or "")


def fmt_valor(c) -> str:
    """Centavos -> '1.234,56' como a grade exibe (vazio para zero)."""
    return f"{(c or 0) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if c else ""


def assinatura(r) -> str:
    """Resumo dos valores que a pessoa VIU na grade (campo oculto): diz se ela mexeu na linha ou não. Calculado do
    mesmo jeito que o envio do formulário, a partir do que a grade exibe."""
    exibido = {f"{k}_{r['id']}": (fmt_valor(r[k]) if k in ("bruto", *RET) else (r[k] or "")) for k in CAMPOS_GRADE}
    return repr_assin(_grade_do_form(exibido, r["id"]))


def salvar_grade(con: sqlite3.Connection, lid: int, form, quem: str, agora=None) -> Dict:
    """Grava as edições da grade (campo_<id>). Salvar = linha conferida (limpa as marcas de 'conferir').

    Trabalho simultâneo (02/12/2026, 'lote único protegido'): grava SÓ as linhas que a pessoa alterou. Cada linha vai
    com a versão e a assinatura do que foi exibido; se um colega gravou a mesma linha depois disso, a alteração NÃO
    sobrescreve e volta como conflito. Linha não alterada e já mudada por outro = mantém a do colega, sem aviso."""
    salvas, conflitos = 0, []
    for r in linhas(con, lid):
        if r["proc"] not in ("PRONTA", "ERRO") and r["origem"] != "MANUAL":
            continue
        rid = r["id"]
        if f"numero_{rid}" not in form:
            continue
        novo, atual = _grade_do_form(form, rid), _grade_do_banco(r)
        try:
            versao_vista = int(form.get(f"versao_{rid}", ""))
        except ValueError:
            versao_vista = None   # formulário antigo (sem versão): trata como versão atual
        mesma_versao = versao_vista is None or versao_vista == r["versao"]
        mexeu = form.get(f"assin_{rid}") != repr_assin(novo)
        if novo == atual:
            # nada a gravar nos valores; confirmar a linha só se ninguém a mudou desde que foi exibida
            if mesma_versao and (r["conferir"] or r["proc"] == "ERRO"):
                con.execute("UPDATE nf_linhas SET conferir = '', proc = CASE WHEN proc = 'ERRO' THEN 'PRONTA' ELSE proc "
                            "END, atualizado_em = ?, atualizado_por = ? WHERE id = ? AND versao = ?",
                            (db.agora_txt(agora), quem, rid, r["versao"]))
                salvas += 1
            continue
        if not mesma_versao:
            if mexeu:
                conflitos.append(f"NF {r['numero'] or rid} ({r['fornecedor'] or r['arquivo_nome'] or 'sem nome'}): "
                                 f"alterada por {r['atualizado_por'] or 'outra pessoa'} em "
                                 f"{(r['atualizado_em'] or '')[11:16] or '—'}; sua alteração não foi gravada")
            continue   # não mexeu: fica o que o colega gravou
        (emissao, numero, fornecedor, doc, bruto, *resto) = novo
        rets, (deb, cred, compl) = resto[:len(RET)], resto[len(RET):]
        # o aviso "valor líquido utilizado" some só se a pessoa trocar o valor (confirmar sem mudar mantém o aviso)
        bruto_liq = 1 if r["bruto_liquido"] and bruto == r["bruto"] else 0
        sug_deb = r["sugestao_debito"] if deb == (r["conta_debito"] or "") else None
        cur = con.execute(
            "UPDATE nf_linhas SET bruto_liquido = ?, sugestao_debito = ?, emissao = ?, numero = ?, fornecedor = ?, "
            "documento = ?, bruto = ?, " + ", ".join(f"{k} = ?" for k in RET) + ", conta_debito = ?, conta_credito = ?, "
            "complemento = ?, conferir = '', proc = CASE WHEN proc = 'ERRO' THEN 'PRONTA' ELSE proc END, "
            "atualizado_em = ?, atualizado_por = ? WHERE id = ? AND versao = ?",
            (bruto_liq, sug_deb, emissao, numero, fornecedor, doc, bruto, *rets, deb, cred, compl,
             db.agora_txt(agora), quem, rid, r["versao"]))
        if cur.rowcount:
            salvas += 1
        else:   # outro salvamento passou entre a leitura e a gravação
            conflitos.append(f"NF {r['numero'] or rid}: alterada por outra pessoa agora há pouco; sua alteração não "
                             "foi gravada")
    con.execute("UPDATE nf_lotes SET atualizado_em = ? WHERE id = ?", (db.agora_txt(agora), lid))
    return {"salvas": salvas, "conflitos": conflitos}


def repr_assin(valores: tuple) -> str:
    return hashlib.sha256(repr(valores).encode("utf-8")).hexdigest()[:16]


def completar_lote(con: sqlite3.Connection, lid: int, pasta_base: Path, quem: str, agora=None) -> Dict[str, int]:
    """Preenche SÓ os campos vazios das linhas já lidas (nunca sobrescreve o que a pessoa digitou): valor bruto
    (releitura do texto guardado; sem bruto, o líquido com aviso) e contas débito/crédito sugeridas."""
    lt = lote(con, lid)
    st = {"bruto": 0, "bruto_liquido": 0, "credito": 0, "debito": 0}
    for r in linhas(con, lid):
        if r["proc"] != "PRONTA":
            continue
        campos: Dict[str, object] = {}
        conferir = [c for c in (r["conferir"] or "").split(",") if c]
        if not r["bruto"]:
            novo = nf_extrator.extrair_texto(r["texto"] or "", r["arquivo_nome"] or "", lt["empresa"]).bruto \
                if r["origem"] in ("PDF", "OCR") else 0
            if novo:
                campos["bruto"] = novo
                st["bruto"] += 1
            elif r["liquido_doc"]:
                campos.update(bruto=r["liquido_doc"], bruto_liquido=1)
                conferir = [c for c in conferir if c != "valor"] + ["valor bruto = líquido"]
                st["bruto_liquido"] += 1
        if not r["conta_credito"] or not r["conta_debito"]:
            s = sugerir(con, lt["empresa"], r["documento"] or "", r["fornecedor"] or "", pasta_base)
            if not r["conta_credito"] and s["conta_credito"]:
                campos.update(conta_credito=s["conta_credito"], sugestao=s["sugestao"])
                conferir += [c for c in s["conferir"] if c not in conferir]
                st["credito"] += 1
            credito = campos.get("conta_credito") or r["conta_credito"]
            if not r["conta_debito"]:
                d = _debito_razao(con, lt["empresa"], credito or "", r["fornecedor"] or "") if credito != \
                    s["conta_credito"] else {k: s[k] for k in ("conta_debito", "sugestao_debito")}
                if d.get("conta_debito"):
                    campos.update(conta_debito=d["conta_debito"], sugestao_debito=d["sugestao_debito"])
                    st["debito"] += 1
        if campos:
            campos["conferir"] = ",".join(conferir)
            con.execute("UPDATE nf_linhas SET " + ", ".join(f"{k} = ?" for k in campos) +
                        ", atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                        (*campos.values(), db.agora_txt(agora), quem, r["id"]))
    return st


def gravar_razao(con: sqlite3.Connection, empresa: str, achados) -> Dict:
    """Razão lido -> lancamentos_contabeis (a mesma tabela do Conciliação de Despesas; reenvio não duplica)."""
    from . import despesas_dados
    st = despesas_dados.importar_lancamentos(con, empresa, achados)
    st["periodo"] = achados[0].cabecalho.periodo_txt
    return st


def limpar_temporarios(pasta: Path, idade_min: int = 60) -> int:
    """Apaga sobras da pasta temporária do Razão com mais de 'idade_min' minutos (o envio normal já apaga o seu
    arquivo no fim; isto cobre o servidor desligado no meio de uma leitura). Devolve quantos itens saíram."""
    import shutil
    import time
    pasta = Path(pasta)
    if not pasta.is_dir():
        return 0
    limite, n = time.time() - idade_min * 60, 0
    for item in pasta.iterdir():
        try:
            if item.stat().st_mtime < limite:
                shutil.rmtree(item) if item.is_dir() else item.unlink()
                n += 1
        except OSError:
            pass
    return n


def ler_razao(empresa: str, nome_arquivo: str, conteudo: bytes, pasta_tmp: Path) -> list:
    """Lê o Razão do ERP (.xls/.xlsx) da empresa do lote (fora de transação: arquivo grande leva segundos).
    Serve de histórico para sugerir a conta de despesa."""
    from despesas_auto import leitores
    if Path(nome_arquivo).suffix.lower() not in (".xls", ".xlsx"):
        raise ErroNF("Envie o Razão exportado do ERP em Excel (.xls ou .xlsx).")
    # pasta única por envio: duas pessoas enviando o mesmo arquivo ao mesmo tempo não apagam o arquivo uma da outra
    pasta = Path(pasta_tmp) / f"{hashlib.sha256(conteudo).hexdigest()[:16]}_{uuid.uuid4().hex[:8]}"
    pasta.mkdir(parents=True, exist_ok=True)
    nome_seguro = re.sub(r"[^\w.\- ]", "_", Path(nome_arquivo).name)[:80] or "Razao.xls"
    tmp = pasta / nome_seguro           # o nome original fica como 'arquivo de origem' dos lançamentos
    tmp.write_bytes(conteudo)
    try:
        achados = [a for a in leitores.identificar(tmp)
                   if a.tipo == "LANCAMENTOS" and (a.totais or {}).get("origem") == "RAZAO"]
        if not achados:
            raise ErroNF("O arquivo não foi reconhecido como o relatório Razão do ERP.")
        cnpj = util.so_digitos(achados[0].cabecalho.cnpj or "")
        if cnpj and cnpj != empresa.split("#")[0]:
            raise ErroNF(f"Este Razão é de outra empresa (CNPJ {cnpj}); a empresa escolhida é o CNPJ "
                         f"{empresa.split('#')[0]}.")
        return achados
    finally:
        tmp.unlink(missing_ok=True)
        try:
            pasta.rmdir()
        except OSError:
            pass


def razao_info(con: sqlite3.Connection, empresa: str):
    r = con.execute("SELECT COUNT(*) n, MIN(data) ini, MAX(data) fim FROM lancamentos_contabeis WHERE cnpj = ?",
                    (empresa,)).fetchone()
    return r if r["n"] else None


def excluir_linha(con: sqlite3.Connection, lid: int, linha_id: int) -> None:
    con.execute("UPDATE nf_linhas SET excluida = 1, erro = 'excluída na grade' WHERE id = ? AND lote_id = ?",
                (linha_id, lid))


def situacao(con: sqlite3.Connection, lt, r, contas: Dict[str, str]) -> Dict:
    """Status da linha: erros (bloqueiam a exportação), conferir (bloqueia até salvar) e avisos."""
    erros, avisos = [], []
    if r["proc"] in ("FILA", "PROCESSANDO"):
        return {"tipo": "processando", "texto": "Lendo o arquivo…", "erros": ["em leitura"], "avisos": []}
    if r["proc"] == "ERRO":
        return {"tipo": "erro", "texto": "Erro na leitura: " + (r["erro"] or ""), "erros": ["leitura"], "avisos": []}
    if not r["emissao"]:
        erros.append("data")
    if not r["bruto"] or r["bruto"] <= 0:
        erros.append("valor")
    ret = sum(r[k] or 0 for k in RET)
    if ret > (r["bruto"] or 0):
        erros.append("retenções maiores que o valor")
    for k in RET:
        if r[k] and not contas.get(f"conta_{k}"):
            erros.append(f"conta do {ROTULO_RET[k]} retido")
    for campo, rot in (("conta_debito", "débito"), ("conta_credito", "crédito")):
        if not r[campo]:
            erros.append(f"conta {rot}")
        else:
            m = lucros.checar_conta(con, lt["empresa"], r[campo])
            if m:
                erros.append(m)
    if r["documento"] and len(r["documento"]) not in (11, 14):
        erros.append("CPF/CNPJ")
    if r["emissao"] and r["emissao"][:7] != lt["competencia"]:
        avisos.append(f"emissão fora da competência ({r['emissao'][5:7]}/{r['emissao'][:4]})")
    if r["liquido_doc"] and r["bruto"] and r["liquido_doc"] != r["bruto"] - ret and r["origem"] != "MANUAL":
        avisos.append(f"líquido do documento {lucros.reais(r['liquido_doc'])} difere do calculado "
                      f"{lucros.reais(r['bruto'] - ret)}")
    if r["documento"] and r["numero"]:
        ja = con.execute("SELECT l.id, l.exportado_em FROM nf_linhas x JOIN nf_lotes l ON l.id = x.lote_id "
                         "WHERE l.empresa = ? AND x.documento = ? AND x.numero = ? AND x.excluida = 0 AND x.id <> ? "
                         "AND (l.exportado_em IS NOT NULL OR x.lote_id = ?) LIMIT 1",
                         (lt["empresa"], r["documento"], r["numero"], r["id"], r["lote_id"])).fetchone()
        if ja:
            avisos.append(f"NF já exportada no lote nº {ja['id']}" if ja["exportado_em"] else "NF repetida neste lote")
    conferir = [c for c in (r["conferir"] or "").split(",") if c]
    if erros:
        return {"tipo": "erro", "texto": "Falta/inválido: " + ", ".join(erros), "erros": erros, "avisos": avisos}
    if conferir:
        return {"tipo": "conferir", "texto": "Conferir: " + ", ".join(conferir), "erros": [], "avisos": avisos,
                "conferir": conferir}
    return {"tipo": "aviso" if avisos else "ok", "texto": "; ".join(avisos) if avisos else "OK", "erros": [],
            "avisos": avisos}


def lancamentos_linha(r, contas: Dict[str, str]) -> List[Dict]:
    data = dt.date.fromisoformat(r["emissao"])
    compl = r["complemento"] or complemento(r["numero"], r["fornecedor"], r["descricao"])
    ret = {k: r[k] or 0 for k in RET if r[k]}
    liquido = r["bruto"] - sum(ret.values())
    if not ret:
        return [{"data": data, "deb": r["conta_debito"], "cred": r["conta_credito"], "valor": r["bruto"],
                 "compl": compl, "inicia": True}]
    out = [{"data": data, "deb": r["conta_debito"], "cred": "", "valor": r["bruto"], "compl": compl, "inicia": True}]
    if liquido:
        out.append({"data": data, "deb": "", "cred": r["conta_credito"], "valor": liquido, "compl": compl,
                    "inicia": False})
    for k, v in ret.items():
        out.append({"data": data, "deb": "", "cred": contas[f"conta_{k}"], "valor": v,
                    "compl": lucros.limpar_complemento(f"{ROTULO_RET[k]} RETIDO - {compl}")[:200], "inicia": False})
    return out


def exportar(con: sqlite3.Connection, lid: int, quem: str, agora=None) -> Dict:
    lt = lote(con, lid)
    contas = contas_padrao(con, lt["empresa"])
    ls = linhas(con, lid)
    if not ls:
        raise ErroNF("O lote não tem linhas.")
    problemas = []
    for r in ls:
        st = situacao(con, lt, r, contas)
        ident = f"{r['numero'] or r['arquivo_nome'] or 'linha ' + str(r['id'])}"
        if st["tipo"] in ("erro", "processando"):
            problemas.append(f"{ident}: {st['texto']}")
        elif st["tipo"] == "conferir":
            problemas.append(f"{ident}: {st['texto']} (corrija e clique em Salvar)")
    if problemas:
        raise ErroNF(problemas)
    hist = contas["historico"]
    saida = []
    for r in ls:
        for l in lancamentos_linha(r, contas):
            saida.append(";".join([f"{l['data']:%d/%m/%Y}", l["deb"], l["cred"], lucros.valor_txt(l["valor"]), hist,
                                   lucros.limpar_complemento(l["compl"])[:200], "1" if l["inicia"] else "",
                                   "", "", ""]))
    conteudo = ("\r\n".join(saida) + "\r\n").encode("cp1252", errors="replace")
    agora_txt = db.agora_txt(agora)
    con.execute("BEGIN IMMEDIATE")
    try:
        con.execute("UPDATE nf_lotes SET situacao = 'EXPORTADO', exportado_em = ?, exportado_por = ?, lanctos = ?, "
                    "atualizado_em = ? WHERE id = ?", (agora_txt, quem, conteudo, agora_txt, lid))
        for r in ls:   # aprende o vínculo (dado validado na exportação)
            if r["documento"]:
                con.execute("INSERT INTO nf_vinculos (empresa, documento, nome, conta_debito, conta_credito, usos, "
                            "atualizado_em, atualizado_por) VALUES (?, ?, ?, ?, ?, 1, ?, ?) "
                            "ON CONFLICT(empresa, documento) DO UPDATE SET nome = excluded.nome, "
                            "conta_debito = excluded.conta_debito, conta_credito = excluded.conta_credito, "
                            "usos = usos + 1, atualizado_em = excluded.atualizado_em, "
                            "atualizado_por = excluded.atualizado_por",
                            (lt["empresa"], r["documento"], r["fornecedor"], r["conta_debito"], r["conta_credito"],
                             agora_txt, quem))
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return {"linhas": len(ls), "lancamentos": len(saida), "total": sum(r["bruto"] for r in ls)}
