"""Aplicação web (Flask) - Sistema de Gestão Contábil e Fiscal.

Login individual; colaborador vê só o próprio departamento; Admin vê tudo, gerencia senhas (redefinição com senha
temporária) e consulta o log de acessos e atividades. O módulo Conciliação de Despesas (Fases 2 a 5) é um gancho do Contábil.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import logging
import math
import secrets
import sys
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import urlsplit

import json
import re
import tempfile
import zipfile
from decimal import Decimal

from flask import (Flask, Response, abort, flash, g, redirect, render_template, request, send_file, session, url_for)

from despesas_auto import VERSAO, leitores, util
from . import analise, analise_leitores, bancos_extrato, participantes_nfe, pendencias_fiscal, retificacoes, trabalhos
from . import (auth, backup, calc_excel, confronto_nfe, confronto_nfe_word, carteira, danfe_lote, chat, historico_mva, cofre, conferencia, db, depara, despesas_dados, etapas, execucoes, gestao,
               guia_erp, icones, lucros, nf_servicos, pops, presenca,
               agenda, comprovantes, fiscal_carga, fotos, perfil_fiscal, tarefas, tutorial, versao_codigo)

VERSAO_SISTEMA = "2.0"  # Gestão Contábil e Fiscal (o motor Despesas mantém a própria versão: despesas_auto.VERSAO)

PASTA_APP = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
             else Path(__file__).resolve().parents[1])
ENDPOINTS_PUBLICOS = {"login", "configurar", "static", "saude"}
# telas exclusivas do Admin
ENDPOINTS_ADMIN = {"acessos", "acessos_csv", "senhas", "usuario_salvar", "senha_redefinir", "senha_visualizar",
                   "configuracoes", "empresas_importar", "empresa_salvar", "empresa_desativar", "empresa_reativar",
                   "tarefas_gerar", "tarefas_inicio", "feriado_salvar", "feriado_excluir",
                   "fazer_backup", "gancho_salvar", "gancho_alternar",
                   "usuario_excluir", "usuario_restaurar", "pop_novo", "pop_editar", "pop_salvar", "pop_versao",
                   "chat_grupo_salvar", "chat_grupo_ver", "chat_grupo_foto_salvar", "portal_salvar", "usuario_foto", "testar_restauro",
                   "baixar_chave",
                   # aba Análise (04/12/2026, decisão do usuário: por enquanto só o Admin)
                   "analise_tela", "analise_importar", "analise_dados", "analise_movimentos", "analise_contas",
                   "analise_natureza", "analise_banco", "analise_desfazer"}
# atalho do Portal na barra superior (26/11/2026, decisão da diretoria: só um link, sem integração)
PORTAL_PADRAO = "https://example.com/"
# polling (presença e chat): não conta como atividade, a sessão expira por inatividade como antes
ENDPOINTS_POLLING = {"presenca_sinal", "chat_novidades", "chat_lista_api", "chat_conversa_api"}
# módulo Conciliação de Despesas: do departamento Contábil, mas exclusivo do Admin desde 25/11/2026 (pedido do usuário)
ABAS_CALCULOS = {   # setor -> abas da tela Cálculos (templates calculos_<setor>.html, cálculo em static/calculos.js)
    # 03/12/2026 (pedido do usuário): Contábil só Distribuição de Lucros; Fiscal só ICMS-ST por NF e Confronto de NF-e.
    # As retiradas ficaram OCULTAS (código mantido; o template só desenha a seção da aba que está aqui):
    # Contábil depreciacao/juros/rateio/liquidez; Fiscal difal/st/simples/retencoes. Para voltar, recoloque na lista.
    "CONTABIL": [("lucros", "Distribuição de Lucros")],
    # 03/12/2026 (pedido do usuário): + Antecipação (Calculadora_Antecipacao_500_itens.xlsm), ao lado da ICMS-ST por NF.
    # 03/12/2026 (pedido do usuário): + DANFE em lote (danfe_lote.py; XML -> PDF na hora, nada gravado).
    "FISCAL": [("stnf", "ICMS-ST por NF"), ("antec", "Antecipação"), ("confronto", "Confronto de NF-e"),
               ("danfe", "DANFE em lote")],
    "DP": [("extras", "Horas Extras e Adicional Noturno"), ("ferias", "Férias"), ("decimo", "13º Salário"),
           ("encargos", "Encargos sobre Folha"), ("escala", "Escala 5x2")]}
ENDPOINTS_DESPESAS = {"despesas", "nova_execucao", "ver_execucao", "gerar_execucao", "baixar_arquivo", "baixar_zip",
                      "ver_conferencia", "conferencia_pdf", "ver_depara", "salvar_depara", "historico",
                      "como_baixar", "ajuda", "ajuda_pdf", "despesas_linhas", "despesas_vincular",
                      "despesas_desvincular", "despesas_conciliar", "despesas_competencia", "despesas_exportar",
                      "despesas_movimento", "despesas_parametros", "despesas_regras", "despesas_regra_alternar",
                      "despesas_regras_reaplicar"}
# liberados mesmo com troca de senha obrigatória pendente
ENDPOINTS_TROCA_SENHA = {"minha_senha", "sair"}
ABA_INTERVALO = dt.timedelta(minutes=10)  # "Acessou aba X" não se repete no log dentro deste intervalo
POR_PAGINA = 100
log = logging.getLogger("sistema_web")


def criar_app(pasta_dados: Optional[Path] = None, pasta_base: Optional[Path] = None,
              relogio: Optional[Callable[[], dt.datetime]] = None, resolver_maquina: bool = True,
              inatividade_min: int = 60, duracao_max_h: int = 10, modelo: Optional[Path] = None,
              sincrono: bool = False, destino_backup: Optional[Path] = None,
              trabalhos_processos: Optional[int] = None) -> Flask:
    pasta_dados = Path(pasta_dados or PASTA_APP / "dados_sistema")
    pasta_base = Path(pasta_base or PASTA_APP / "base")
    modelo = Path(modelo or Path(getattr(sys, "_MEIPASS", PASTA_APP)) / "modelo" / "Despesas9_modelo.xlsx")
    caminho_db = pasta_dados / "sistema.db"
    db.inicializar(caminho_db, pasta_base)
    execs = execucoes.Execucoes(caminho_db, pasta_dados, pasta_base, modelo, relogio or dt.datetime.now, sincrono)
    execs.recuperar_interrompidas()
    nf_servicos.limpar_temporarios(pasta_dados / "tmp_razao")   # sobras de um envio interrompido (queda de energia)
    leitor_nf = nf_servicos.Leitor(caminho_db, pasta_dados / "nf", pasta_base)   # PDF/OCR em segundo plano
    # DANFE, Word/Excel do Confronto e Excel dos Cálculos em processo separado (03/12/2026, teste de carga: no
    # processo do servidor eles deixavam todas as telas lentas). O servidor (servidor.py) pede 2 processos; sem
    # informar (testes, scripts) rodam no próprio processo, como antes.
    trab = trabalhos.Trabalhos(trabalhos_processos or 0)
    app_extra = {"leitor_nf": leitor_nf, "trabalhos": trab}
    if not sincrono:
        leitor_nf.iniciar()
    cofre_senhas = cofre.Cofre(pasta_dados / "chave_senhas.key")  # chave fora do banco (não vai para o backup)

    app = Flask(__name__)
    cadastro_publico_nfe = participantes_nfe.CacheCnpj()
    con = db.conectar(caminho_db)
    try:
        chave = db.ler_parametro(con, "chave_sessao")
        if not chave:  # chave de assinatura do cookie de sessão, gerada uma vez e guardada no banco local
            chave = secrets.token_hex(32)
            db.gravar_parametro(con, "chave_sessao", chave)
    finally:
        con.close()

    app.config.update(
        SECRET_KEY=chave,
        SESSION_COOKIE_NAME="despesas9_sessao",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Strict",
        PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=duracao_max_h),
        # Cookie só é reenviado quando a sessão muda (03/12/2026, teste de carga): com o padrão do Flask, toda
        # resposta reenviava o cookie, e uma consulta automática (presença/chat) que começou antes de um POST
        # devolvia o cookie antigo e apagava o aviso "flash" do POST. A inatividade continua controlada:
        # session["ultimo"] muda em toda requisição que não é consulta automática (o cookie vai junto).
        SESSION_REFRESH_EACH_REQUEST=False,
        MAX_CONTENT_LENGTH=200 * 1024 * 1024,
        CAMINHO_DB=caminho_db,
        PASTA_DADOS=pasta_dados,
        PASTA_BASE=pasta_base,
    )
    app.extensions["execucoes"] = execs
    app.extensions.update(app_extra)
    bkp = backup.Backup(caminho_db, pasta_dados, pasta_base, destino_backup, relogio or dt.datetime.now)
    app.extensions["backup"] = bkp
    agora: Callable[[], dt.datetime] = relogio or dt.datetime.now
    pres = presenca.Presenca()                      # quem está online (memória; ver presenca.py)
    codigo = versao_codigo.commit_atual(PASTA_APP)   # versão em memória (muda só ao reiniciar)
    app.extensions["presenca"] = pres
    inatividade = dt.timedelta(minutes=inatividade_min)
    duracao_max = dt.timedelta(hours=duracao_max_h)

    # ------------------------------------------------------------------ utilidades
    def ip_cliente() -> str:
        return request.remote_addr or "?"

    def eh_servidor() -> bool:
        return ip_cliente() in ("127.0.0.1", "::1")

    def destino_seguro(alvo: Optional[str]) -> str:
        if alvo:
            partes = urlsplit(alvo)
            if not partes.scheme and not partes.netloc and alvo.startswith("/") and not alvo.startswith("//"):
                return alvo
        return url_for("painel")

    def de_seguro(alvo: Optional[str]) -> Optional[str]:
        """Endereço da lista de origem (param. 'de'), só se for relativo ao próprio sistema."""
        if alvo and alvo.startswith("/") and not alvo.startswith("//") and not urlsplit(alvo).netloc:
            return alvo
        return None

    def link_de() -> str:
        """Endereço atual (com filtros), para a tela de detalhe saber voltar à lista filtrada."""
        return request.full_path.rstrip("?")

    def retorno(padrao: str) -> str:
        return de_seguro(request.args.get("de")) or padrao

    def registrar(evento: str, nome: Optional[str] = None, detalhe: str = "", usuario=None) -> int:
        """Grava no log de acessos/atividades; sem 'usuario' explícito usa quem está logado."""
        usuario = usuario if usuario is not None else g.get("usuario")
        uid = usuario["id"] if usuario is not None else None
        dep = None if usuario is None else ("ADMIN" if usuario["perfil"] == auth.ADMIN else usuario["departamento"])
        nome = nome if nome is not None else (usuario["nome"] if usuario is not None else None)
        id_acesso = auth.registrar(g.con, evento, nome, ip_cliente(), detalhe, agora(), uid, dep)
        if resolver_maquina:
            auth.resolver_maquina_em_segundo_plano(caminho_db, id_acesso, ip_cliente())
        return id_acesso

    def registrar_aba(aba: str) -> None:
        """Registra 'Acessou aba X' (no máximo uma vez a cada 10 min por aba, para o log não virar ruído)."""
        vistas = session.get("abas", {})
        momento = agora()
        ultima = vistas.get(aba)
        try:
            if ultima and momento - dt.datetime.fromisoformat(ultima) < ABA_INTERVALO:
                return
        except ValueError:
            pass
        registrar(auth.ACESSOU_ABA, detalhe=aba)
        vistas[aba] = momento.isoformat(timespec="seconds")
        session["abas"] = vistas

    def eh_admin() -> bool:
        return g.get("usuario") is not None and g.usuario["perfil"] == auth.ADMIN

    def pode_departamento(codigo: Optional[str]) -> bool:
        return eh_admin() or (g.get("usuario") is not None and g.usuario["departamento"] == codigo)

    def negar(motivo: str, mensagem: str = ""):
        registrar(auth.ACESSO_NEGADO, detalhe=f"{motivo} ({request.path})")
        abort(403, mensagem or "Você não tem acesso a esta área. Ela é restrita a outro departamento ou ao Admin.")

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def iniciar_sessao(usuario) -> None:
        session.clear()
        session.permanent = True
        momento = agora().isoformat(timespec="seconds")
        session.update(uid=usuario["id"], inicio=momento, ultimo=momento, senha_versao=usuario["senha_versao"],
                       csrf=secrets.token_urlsafe(32))

    def portal_logo() -> Optional[str]:
        """Logo oficial do Portal, se o escritório colocar o arquivo em static/ (senão a barra mostra o selo de texto)."""
        for nome in ("portal_logo.svg", "portal_logo.png"):
            if (Path(app.static_folder) / nome).exists():
                return nome
        return None

    def estatico(nome: str) -> str:
        """URL de arquivo estático com a data de modificação: o navegador baixa de novo quando o arquivo muda."""
        try:
            v = int((Path(app.static_folder) / nome).stat().st_mtime)
        except OSError:
            v = 0
        return url_for("static", filename=nome, v=v)

    def natal_ativo() -> bool:
        """Gorro de Papai Noel no login (30/11/2026): de 30/11 a 25/12 de todo ano, pela data do servidor."""
        hoje = agora().date()
        return (hoje.month == 11 and hoje.day >= 30) or (hoje.month == 12 and hoje.day <= 25)

    app.jinja_env.globals.update(csrf_token=csrf_token, versao=VERSAO, estatico=estatico, link_de=link_de, retorno=retorno,
                                 natal_ativo=natal_ativo, codigo_sistema=codigo)
    app.jinja_env.filters["rotulo"] = lambda evento: auth.ROTULOS.get(evento, evento)
    app.jinja_env.filters["cnpj"] = lambda c: util.formata_cnpj(c or "")
    app.jinja_env.filters["status"] = lambda s: execucoes.STATUS_ROTULO.get(s, s)
    app.jinja_env.filters["acao"] = lambda a: execucoes.ACAO_ROTULO.get(a, a)
    app.jinja_env.filters["kb"] = lambda n: f"{(n or 0) / 1024:,.0f} KB".replace(",", ".")

    @app.template_filter("pessoa")
    def pessoa(nome: Optional[str]) -> str:
        """Nome guardado no histórico (texto): marca '(conta excluída)' se a conta foi excluída (decisão 25/11/2026)."""
        if not nome:
            return nome or ""
        if "nomes_excluidos" not in g:
            g.nomes_excluidos = gestao.nomes_excluidos(g.con) if g.get("con") is not None else set()
        return nome + gestao.MARCA_EXCLUIDO if nome in g.nomes_excluidos else nome

    @app.template_filter("moeda")
    def moeda(valor) -> str:
        txt = f"{Decimal(str(valor or 0)):,.2f}"
        return "R$ " + txt.replace(",", "X").replace(".", ",").replace("X", ".")

    @app.template_filter("data_br")
    def data_br(valor: Optional[str]) -> str:
        if not valor:
            return ""
        try:
            return dt.datetime.strptime(valor, "%Y-%m-%d %H:%M:%S").strftime("%d/%m/%Y %H:%M:%S")
        except ValueError:
            return valor

    pasta_comprovantes = pasta_dados / "comprovantes"
    expurgo = {"ultimo": dt.datetime.min}

    # ------------------------------------------------------------------ ciclo da requisição
    @app.before_request
    def antes():
        g.con = db.conectar(caminho_db)
        if request.endpoint in {"confronto_previa", "confronto_executar", "confronto_excel", "confronto_word"}:
            # Antes de request.form: inclui o limite no parser multipart do Flask.
            request.max_content_length = confronto_nfe.MAX_TOTAL + 1024 * 1024
        elif request.endpoint in {"danfe_analisar", "danfe_baixar"}:
            request.max_content_length = danfe_lote.MAX_TOTAL + 1024 * 1024
        if request.method == "POST":
            enviado = request.form.get("csrf", "")
            if not enviado or not secrets.compare_digest(enviado, session.get("csrf", "")):
                abort(400, "Formulário expirado. Recarregue a página e tente novamente.")
        if request.endpoint in ENDPOINTS_PUBLICOS:
            return None
        if not auth.existe_admin(g.con):
            return redirect(url_for("configurar"))
        uid = session.get("uid")
        if not uid:
            return redirect(url_for("login", proximo=request.full_path.rstrip("?")))
        usuario = g.con.execute("SELECT u.*, d.nome dep_nome FROM usuarios u LEFT JOIN departamentos d "
                                "ON d.codigo = u.departamento WHERE u.id = ?", (uid,)).fetchone()
        momento = agora()
        try:
            inicio = dt.datetime.fromisoformat(session["inicio"])
            ultimo = dt.datetime.fromisoformat(session["ultimo"])
        except (KeyError, ValueError):
            inicio = ultimo = dt.datetime.min
        motivo = None
        if usuario is None or not usuario["ativo"]:
            motivo = "usuário desativado"
        elif session.get("senha_versao") != usuario["senha_versao"]:
            motivo = "senha ou acesso do usuário foi alterado"
        elif momento - ultimo > inatividade:
            motivo = f"inatividade maior que {inatividade_min} min"
        elif momento - inicio > duracao_max:
            motivo = f"sessão maior que {duracao_max_h} h"
        if motivo:
            if usuario is not None:
                pres.sair_de_tudo(usuario["id"], momento)
                pres.gravar(g.con, usuario["id"], momento, forcar=True)
            registrar(auth.SESSAO_EXPIRADA, usuario["nome"] if usuario else None, motivo, usuario=usuario)
            session.clear()
            flash(f"Sua sessão foi encerrada ({motivo}). Entre novamente.", "aviso")
            return redirect(url_for("login"))
        if request.endpoint not in ENDPOINTS_POLLING:   # sinal de presença/chat não conta como atividade
            session["ultimo"] = momento.isoformat(timespec="seconds")
        g.usuario = usuario
        g.nome = usuario["nome"]
        if usuario["trocar_senha"] and request.endpoint not in ENDPOINTS_TROCA_SENHA:
            return redirect(url_for("minha_senha"))
        if request.method == "GET" and request.endpoint != "static":
            if momento - expurgo["ultimo"] > dt.timedelta(hours=1):          # comprovantes com mais de 1 mês
                expurgo["ultimo"] = momento
                n_exp = comprovantes.expurgar(g.con, pasta_comprovantes, momento)
                if n_exp:
                    registrar(auth.TAREFA, nome="Sistema", usuario=None,
                              detalhe=f"Apagou {n_exp} comprovante(s) com mais de 1 mês (fica o registro)")
            gerado = tarefas.gerar_automatico(g.con, momento.date(), momento)   # 1x por competência
            if gerado and gerado["criadas"]:
                registrar(auth.TAREFA, nome="Sistema", detalhe=f"Gerou {gerado['criadas']} tarefa(s) da competência "
                                                               f"{tarefas.comp_br(gerado['competencia'])} (automático)",
                          usuario=None)
        if request.endpoint in ENDPOINTS_ADMIN and not eh_admin():
            negar("área exclusiva do Admin")
        if request.endpoint in ENDPOINTS_DESPESAS and not eh_admin():
            negar("módulo Conciliação de Despesas (somente Admin)")   # 25/11/2026: exclusivo do Admin (telas e rotas)
        return None

    @app.teardown_request
    def depois(_exc):
        con = g.pop("con", None)
        if con is not None:
            con.close()

    @app.after_request
    def cabecalhos(resp: Response) -> Response:
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store"
        if request.endpoint == "static" and request.args.get("v") and resp.status_code in (200, 304):
            # URL com ?v=<data do arquivo> (estatico()): muda quando o arquivo muda, então pode ficar no cache
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return comprimir(resp)

    # Compressão gzip (02/12/2026): HTML, CSS, JS, JSON e SVG chegam ~5x menores pela rede. Estáticos comprimidos
    # uma vez por versão do arquivo (memória); downloads (anexos) e respostas pequenas ficam como estão.
    COMPRIMIVEIS = {"text/html", "text/css", "application/javascript", "text/javascript", "application/json",
                    "image/svg+xml", "text/plain"}
    gz_estaticos: dict = {}

    def comprimir(resp: Response) -> Response:
        if (resp.status_code != 200 or resp.mimetype not in COMPRIMIVEIS or "Content-Encoding" in resp.headers
                or "gzip" not in request.headers.get("Accept-Encoding", "").lower() or request.method == "HEAD"
                or "attachment" in resp.headers.get("Content-Disposition", "")):
            return resp
        resp.headers.add("Vary", "Accept-Encoding")
        if request.endpoint == "static":
            arq = Path(app.static_folder) / (request.view_args or {}).get("filename", "")
            try:
                chave = (str(arq), arq.stat().st_mtime_ns)
            except OSError:
                return resp
            if chave not in gz_estaticos:
                if len(gz_estaticos) > 200:
                    gz_estaticos.clear()
                gz_estaticos[chave] = gzip.compress(arq.read_bytes(), 6)
            dados = gz_estaticos[chave]
            resp.direct_passthrough = False
        else:
            if resp.is_streamed:
                return resp
            bruto = resp.get_data()
            if len(bruto) < 1024:
                return resp
            dados = gzip.compress(bruto, 6)
        resp.set_data(dados)
        resp.headers["Content-Encoding"] = "gzip"
        return resp

    @app.errorhandler(400)
    def erro_400(exc):
        return render_template("erro.html", titulo="Requisição inválida", mensagem=exc.description), 400

    @app.errorhandler(403)
    def erro_403(exc):
        return render_template("erro.html", titulo="Acesso negado", mensagem=exc.description), 403

    @app.errorhandler(405)
    def erro_405(_exc):
        return render_template("erro.html", titulo="Ação não disponível",
                               mensagem="Esta ação não pode ser feita por este endereço. Volte à tela anterior e use "
                                        "os botões da página."), 405

    @app.errorhandler(413)
    def erro_413(_exc):
        return render_template("erro.html", titulo="Arquivo grande demais",
                               mensagem="O envio passou do limite de 200 MB. Envie os arquivos em partes menores."), 413

    @app.errorhandler(404)
    def erro_404(_exc):
        return render_template("erro.html", titulo="Página não encontrada",
                               mensagem="O endereço acessado não existe."), 404

    @app.errorhandler(500)
    def erro_500(exc):
        log.exception("Erro interno: %s", exc)
        return render_template("erro.html", titulo="Erro inesperado",
                               mensagem="Ocorreu um erro inesperado. Os detalhes foram gravados no log técnico."), 500

    # ------------------------------------------------------------------ rotas públicas
    @app.get("/saude")
    def saude():
        return {"status": "ok", "versao": VERSAO, "codigo": codigo,
                "atualizacao": versao_codigo.atualizacao(PASTA_APP)}

    @app.route("/configurar", methods=["GET", "POST"])
    def configurar():
        if auth.existe_admin(g.con):
            return redirect(url_for("login"))
        if not eh_servidor():
            return render_template("nao_configurado.html"), 403
        erro = None
        form = {"nome": request.form.get("nome", ""), "login": request.form.get("login", "admin")}
        if request.method == "POST":
            try:
                auth.validar_nova_senha(request.form.get("senha", ""), request.form.get("confirmacao", ""))
                uid, _ = gestao.criar_usuario(g.con, form["login"], form["nome"], auth.ADMIN, "",
                                              request.form.get("senha", ""), agora(), cofre_senhas)
            except (auth.SenhaInvalida, gestao.ErroGestao) as exc:
                erro = str(exc)
            else:
                usuario = g.con.execute("SELECT * FROM usuarios WHERE id = ?", (uid,)).fetchone()
                registrar(auth.SENHA_DEFINIDA, detalhe="Admin criado no primeiro uso (PC servidor)", usuario=usuario)
                flash("Administrador criado. Agora entre no sistema.", "sucesso")
                return redirect(url_for("login"))
        return render_template("configurar.html", erro=erro, minimo=auth.TAMANHO_MINIMO_SENHA, form=form)

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not auth.existe_admin(g.con):
            return redirect(url_for("configurar"))
        proximo = request.values.get("proximo", "")
        login_digitado = (request.form.get("usuario") or request.cookies.get("sgcf_usuario", "")).strip()[:30]
        if request.method == "GET":
            if session.get("uid"):
                return redirect(destino_seguro(proximo))
            return render_template("login.html", usuario=login_digitado, proximo=proximo)
        if not login_digitado:
            return render_template("login.html", erro="Informe seu usuário.", usuario="", proximo=proximo), 400
        momento = agora()
        bloqueio = auth.bloqueado_ate(g.con, ip_cliente(), momento)
        if bloqueio:
            registrar(auth.LOGIN_BLOQUEADO, login_digitado, f"bloqueado até {bloqueio:%H:%M:%S}")
            minutos = max(1, math.ceil((bloqueio - momento).total_seconds() / 60))
            erro = (f"Muitas tentativas com senha incorreta neste computador. "
                    f"Tente novamente em {minutos} minuto(s).")
            return render_template("login.html", erro=erro, usuario=login_digitado, proximo=proximo), 429
        usuario = auth.autenticar(g.con, login_digitado, request.form.get("senha", ""), cofre_senhas)
        if usuario is None:
            registrar(auth.LOGIN_FALHA, login_digitado, "usuário ou senha incorretos")
            return render_template("login.html", erro="Usuário ou senha incorretos.", usuario=login_digitado,
                                   proximo=proximo), 401
        iniciar_sessao(usuario)
        registrar(auth.LOGIN_OK, usuario=usuario)
        resp = redirect(destino_seguro(proximo))
        resp.set_cookie("sgcf_usuario", usuario["login"], max_age=365 * 24 * 3600, httponly=True, samesite="Strict")
        return resp

    # ------------------------------------------------------------------ rotas autenticadas
    @app.post("/sair")
    def sair():
        pres.sair_de_tudo(g.usuario["id"], agora())
        pres.gravar(g.con, g.usuario["id"], agora(), forcar=True)
        registrar(auth.LOGOUT)
        session.clear()
        flash("Você saiu do sistema.", "sucesso")
        return redirect(url_for("login"))

    @app.context_processor
    def contexto_menu():
        usuario = g.get("usuario")
        if usuario is None:
            return {}
        deps = [d for d in gestao.departamentos(g.con) if pode_departamento(d["codigo"])]
        if request.endpoint == "ver_departamento":
            dep_ativo = (request.view_args or {}).get("codigo")
        elif (request.endpoint or "").startswith("nf_"):
            dep_ativo = "CONTABIL"
        elif request.endpoint == "calculos":
            dep_ativo = str((request.view_args or {}).get("setor", "")).upper()
        elif request.endpoint in ENDPOINTS_DESPESAS:
            dep_ativo = "CONTABIL"
        else:
            dep_ativo = None
        notifs = gestao.notificacoes(g.con, usuario, agora())
        partes = usuario["nome"].split()
        iniciais = (partes[0][0] + (partes[-1][0] if len(partes) > 1 else "")).upper()
        mapa_fotos = {r["id"]: estatico(fotos.arquivo(r["foto"])) for r in g.con.execute(
            "SELECT id, foto FROM usuarios WHERE foto IS NOT NULL AND ativo = 1") if fotos.arquivo(r["foto"])}
        return {"usuario": usuario, "admin": eh_admin(), "deps_menu": deps, "dep_ativo": dep_ativo,
                "iniciais": iniciais, "foto_url": mapa_fotos.get(usuario["id"]), "fotos_mapa": mapa_fotos, "no_despesas": request.endpoint in ENDPOINTS_DESPESAS,
                "calculos_setores": ABAS_CALCULOS,
                "online_ids": pres.online(agora()) | {usuario["id"]}, "presenca_intervalo": presenca.INTERVALO,
                "ganchos_menu": {d["codigo"]: gestao.ganchos(g.con, d["codigo"], admin=eh_admin()) for d in deps},
                "notificacoes": notifs, "nao_lidas": sum(1 for n in notifs if not n["lida"]),
                "pops_tela": pops.da_tela(g.con, usuario, request.endpoint),
                "chat_reacoes": chat.REACOES, "chat_aviso": chat.AVISO,
                "portal_url": db.ler_parametro(g.con, "portal_url") or PORTAL_PADRAO, "portal_logo": portal_logo(),
                "rotulo_usuario": gestao.rotulo_usuario}

    @app.get("/")
    def painel():
        if not eh_admin():
            return redirect(url_for("minhas_tarefas"))
        registrar_aba("Visão Geral")
        deps = gestao.departamentos(g.con)
        recentes = g.con.execute("SELECT a.*, d.nome dep_nome, d.sigla dep_sigla FROM acessos a LEFT JOIN departamentos d "
                                 "ON d.codigo = a.departamento ORDER BY a.id DESC LIMIT 8").fetchall()
        usuarios = [u for u in gestao.usuarios(g.con) if u["ativo"]]
        sit = bkp.situacao(g.con)
        atrasado = bool(sit["destino"]) and (not sit["ultimo_ok"] or agora() - dt.datetime.strptime(
            sit["ultimo_ok"], "%Y-%m-%d %H:%M:%S") > dt.timedelta(hours=48))
        momento = agora()
        equipe = presenca.equipe(g.con, pres, momento, pres.online(momento) | {g.usuario["id"]}, admin=True)
        return render_template("visao_geral.html", equipe=equipe, deps=deps, recentes=recentes,
                               usuarios=usuarios, ganchos={d["codigo"]: gestao.ganchos(g.con, d["codigo"])
                                                           for d in deps},
                               backup=sit, backup_atrasado=atrasado,
                               comp=tarefas.competencia_em_trabalho(g.con, agora().date()),
                               indicadores=tarefas.indicadores(g.con, tarefas.competencia_em_trabalho(g.con, agora().date()),
                                                               agora().date()))

    @app.get("/despesas")
    def despesas():
        registrar_aba("Conciliação de Despesas")
        empresas = empresas_com_base()  # só as que têm base do Despesas (a carteira tem todos os clientes)
        ultimas = g.con.execute("SELECT * FROM execucoes ORDER BY id DESC LIMIT 5").fetchall()
        vigentes = g.con.execute("SELECT COUNT(*) n FROM execucao_competencias WHERE vigente = 1").fetchone()["n"]
        return render_template("despesas.html", empresas=empresas, ultimas=ultimas, vigentes=vigentes,
                               loads=json.loads)

    @app.post("/backup")
    def fazer_backup():
        ok, msg = bkp.executar(g.nome)
        flash(msg, "sucesso" if ok else "erro")
        return redirect(url_for("configuracoes"))

    @app.post("/configuracoes/testar-restauro")
    def testar_restauro():
        ok, msg = bkp.testar_restauro()
        registrar(auth.USUARIO, detalhe=f"Testou o restauro do backup: {msg}")
        flash(msg, "sucesso" if ok else "erro")
        return redirect(url_for("configuracoes") + "#continuidade")

    @app.post("/configuracoes/chave")
    def baixar_chave():
        """Cópia da chave que decifra as senhas visíveis ao Admin (fica fora do backup de propósito)."""
        arq = pasta_dados / "chave_senhas.key"
        if not arq.exists():
            flash("A chave ainda não existe (é criada quando a primeira senha é gravada).", "aviso")
            return redirect(url_for("configuracoes") + "#continuidade")
        registrar(auth.SENHA_VISUALIZADA, detalhe="Baixou uma cópia da chave das senhas (para guardar em local seguro)")
        return send_file(arq, as_attachment=True, download_name=f"chave_senhas_sgcf_{agora():%Y%m%d}.key",
                         mimetype="application/octet-stream", max_age=0)

    @app.get("/configuracoes")
    def configuracoes():
        registrar_aba("Configurações")
        sit = bkp.situacao(g.con)
        return render_template("configuracoes.html", backup=sit, pasta_base=pasta_base, pasta_dados=pasta_dados,
                               feriados=g.con.execute("SELECT * FROM feriados ORDER BY data, uf, municipio").fetchall(), ufs=perfil_fiscal.UFS,
                               comp=tarefas.competencia_em_trabalho(g.con, agora().date()),
                               inicio=db.ler_parametro(g.con, "tarefas_inicio") or "",
                               portal_url=db.ler_parametro(g.con, "portal_url") or PORTAL_PADRAO)

    @app.post("/configuracoes/portal")
    def portal_salvar():
        url = (request.form.get("portal_url") or "").strip()
        if not re.match(r"https?://[^\s<>\"']+$", url, re.I):
            flash("Endereço inválido: use um link começando com https://", "erro")
        else:
            db.gravar_parametro(g.con, "portal_url", url)
            registrar(auth.USUARIO, detalhe=f"Alterou o endereço do atalho do Portal para {url}")
            flash("Atalho do Portal atualizado.", "sucesso")
        return redirect(url_for("configuracoes"))

    # ------------------------------------------------------------------ departamentos
    def carregar_departamento(codigo: str):
        dep = gestao.departamento(g.con, codigo)
        if dep is None:
            abort(404)
        if not pode_departamento(codigo):
            negar(f"departamento {dep['nome']}")
        return dep

    @app.get("/departamento/<codigo>")
    def ver_departamento(codigo: str):
        dep = carregar_departamento(codigo)
        registrar_aba(dep["nome"])
        esteira = None
        if codigo in carteira.SETORES:
            hoje = agora().date()
            comp = tarefas.competencia_em_trabalho(g.con, hoje)
            so_minhas = not ve_setor_inteiro(codigo)   # colaborador: só as empresas sob sua responsabilidade
            lista_t = tarefas.listar(g.con, hoje, codigo, comp, str(g.usuario["id"]) if so_minhas else "")
            ind = {"total": len(lista_t), "concluidas": sum(t["status"] == "CONCLUIDA" for t in lista_t),
                   "revisao": sum(t["status"] == "REVISAO" for t in lista_t),
                   "atrasadas": sum(t["atrasada"] for t in lista_t),
                   "sem_responsavel": sum(t["responsavel_id"] is None and t["status"] != "CONCLUIDA" for t in lista_t)}
            ind["pct"] = round(100 * ind["concluidas"] / ind["total"]) if ind["total"] else 0
            esteira = {"comp": comp, "comp_br": tarefas.comp_br(comp), "ind": ind,
                       "lista": lista_t, "so_minhas": so_minhas}
        # quadro "Equipe" só para o Admin (30/11/2026, pedido do usuário); colaborador nem recebe a lista
        equipe = presenca.equipe(g.con, pres, agora(), pres.online(agora()) | {g.usuario["id"]}, admin=True)             if eh_admin() else []
        pend = pendencias_fiscal.listar(g.con, g.usuario) if codigo in ("FISCAL", "CONTABIL") else []
        retif = retificacoes.abertas_visiveis(g.con, g.usuario) if codigo in ("FISCAL", "CONTABIL") else []
        return render_template("departamento.html", equipe=equipe, dep=dep, esteira=esteira, pend_painel=pend,
                               **_contexto_retif(retif),
                               status_t=tarefas.STATUS, comp_br=tarefas.comp_br,
                               ganchos=gestao.ganchos(g.con, codigo, so_ativos=not eh_admin(), admin=eh_admin()),
                               modulos_disp=gestao.modulos_disponiveis(g.con, codigo) if eh_admin() else {},
                               form=session.pop("form_gestao", None))

    # ------------------------------------------------------------------ ganchos (ferramentas por departamento)
    @app.post("/ganchos/salvar")
    def gancho_salvar():
        dep = request.form.get("departamento", "")
        campos = {k: request.form.get(k, "") for k in ("tipo", "nome", "url", "modulo", "descricao")}
        destino = campos["modulo"] if campos["tipo"] == "MODULO" else campos["url"]
        try:
            gestao.criar_gancho(g.con, dep, campos["tipo"], campos["nome"], destino, campos["descricao"], g.nome,
                                agora())
        except gestao.ErroGestao as exc:
            flash(str(exc), "erro")
            session["form_gestao"] = campos
        else:
            registrar(auth.GANCHO, detalhe=f"Adicionou a ferramenta {campos['nome'] or destino} ({dep})")
            flash("Ferramenta adicionada ao departamento.", "sucesso")
        if not gestao.departamento(g.con, dep):
            return redirect(url_for("painel"))
        return redirect(url_for("ver_departamento", codigo=dep) + "#ferramentas")

    @app.post("/ganchos/<int:gid>/alternar")
    def gancho_alternar(gid: int):
        try:
            ga = gestao.alternar_gancho(g.con, gid)
        except gestao.ErroGestao as exc:
            abort(404, str(exc))
        acao = "Desativou" if ga["ativo"] else "Reativou"
        registrar(auth.GANCHO, detalhe=f"{acao} a ferramenta {ga['nome']} ({ga['departamento']})")
        flash(f"Ferramenta \"{ga['nome']}\" {'desativada' if ga['ativo'] else 'reativada'}.", "sucesso")
        return redirect(url_for("ver_departamento", codigo=ga["departamento"]) + "#ferramentas")

    # ------------------------------------------------------------------ v2.1: empresas, carteira e obrigações
    def completar_tarefas() -> None:
        """Obrigação, empresa ou setor novo: cria o que falta na competência em trabalho (sem duplicar)."""
        comp = tarefas.competencia_em_trabalho(g.con, agora().date())
        r = tarefas.gerar(g.con, comp, g.nome, agora())
        if r["criadas"]:
            registrar(auth.TAREFA, detalhe=f"Gerou {r['criadas']} tarefa(s) da competência {tarefas.comp_br(comp)}")
            flash(f"{r['criadas']} tarefa(s) da competência {tarefas.comp_br(comp)} criada(s).", "sucesso")

    def pode_coordenar(dep: str) -> bool:
        """Admin, ou coordenador do próprio setor."""
        u = g.get("usuario")
        return eh_admin() or (u is not None and bool(u["coordenador"]) and u["departamento"] == dep)

    def ve_setor_inteiro(dep: str) -> bool:
        """Tarefas das empresas: Admin (e coordenador do setor) vê todas; colaborador só as que são dele."""
        return pode_coordenar(dep)

    def pode_ver_tarefa(t, editar: bool = False) -> bool:
        """Colaborador abre só as tarefas das suas empresas, ou as que ele revisa (fila de revisão do setor).
        Empresa desativada (02/12/2026): histórico só para Admin e coordenadores, sempre somente leitura."""
        if not pode_departamento(t["departamento"]):
            return False
        if not t["empresa_ativa"]:
            return not editar and ve_historico_desativadas()
        if ve_setor_inteiro(t["departamento"]):
            return True
        uid = g.usuario["id"]
        return uid in (t["responsavel_id"], t["revisor_id"]) or (t["status"] == "REVISAO" and t["revisor_id"] is None)

    def setores_coordenados() -> list:
        return [d for d in carteira.SETORES if pode_coordenar(d)]

    def ve_historico_desativadas() -> bool:
        """Aba Desativadas, ficha e histórico de empresa desativada: Admin e coordenadores (decisão de 02/12/2026)."""
        return eh_admin() or bool(g.get("usuario") is not None and g.usuario["coordenador"])

    def pessoas_do_setor() -> dict:
        lista = g.con.execute("SELECT * FROM usuarios WHERE ativo = 1 ORDER BY nome COLLATE NOCASE").fetchall()
        return {d: [u for u in lista if u["perfil"] == auth.ADMIN or u["departamento"] == d] for d in carteira.SETORES}

    @app.get("/empresas")
    def empresas_lista():
        registrar_aba("Empresas e Carteira")
        f = {k: (request.args.get(k) or "").strip() for k in ("busca", "regime", "setor", "responsavel", "situacao")}
        ve_desat = ve_historico_desativadas()
        f["situacao"] = "DESATIVADAS" if f["situacao"] in ("DESATIVADAS", "INATIVAS") and ve_desat else "ATIVAS"
        lista = carteira.empresas(g.con, f["busca"], f["regime"], f["setor"], f["responsavel"], f["situacao"])
        return render_template("empresas.html", lista=lista, filtros=f, regimes=carteira.REGIMES,
                               contagem=carteira.contagem_situacao(g.con), ve_desativadas=ve_desat,
                               setores=carteira.SETORES, deps={d["codigo"]: d for d in gestao.departamentos(g.con)},
                               pessoas=pessoas_do_setor(), coordena=setores_coordenados(),
                               resumo=carteira.resumo_carteira(g.con),
                               total=g.con.execute("SELECT COUNT(*) n FROM empresas").fetchone()["n"])

    @app.get("/empresas/<cnpj>")
    def empresa_ficha(cnpj: str):
        e = carteira.empresa(g.con, cnpj)
        if e is None:
            abort(404)
        if not e["ativa"] and not ve_historico_desativadas():
            negar(f"ficha da empresa desativada {cnpj}", "Esta empresa está desativada. O histórico fica com o Admin "
                                                         "e os coordenadores.")
        lista_socios = lucros.socios(g.con, cnpj)
        comp_t = tarefas.competencia_em_trabalho(g.con, agora().date())
        return render_template("empresa.html", e=e, comp_t=comp_t, comp_br=tarefas.comp_br,
                               quadro_fiscal=perfil_fiscal.quadro_empresa(g.con, e, "FISCAL", comp_t),
                               caracteristicas=perfil_fiscal.CARACTERISTICAS, ufs=perfil_fiscal.UFS,
                               modos=perfil_fiscal.MODOS, pode_perfil=pode_coordenar("FISCAL"),
                               hist_ajustes=perfil_fiscal.historico_ajustes(g.con, cnpj), regimes=carteira.REGIMES, setores=carteira.SETORES,
                               socios=lista_socios, soma_socios=lucros.soma_participacoes(lista_socios),
                               contas_lucros=lucros.contas_padrao(g.con, cnpj), rotulos_contas=lucros.CONTAS_EMPRESA,
                               plano=lucros.plano_info(g.con, cnpj), pode_lucros=pode_departamento("CONTABIL"),
                               razao=nf_servicos.razao_info(g.con, cnpj),
                               editar_socio=request.args.get("socio", type=int),
                               deps={d["codigo"]: d for d in gestao.departamentos(g.con)}, pessoas=pessoas_do_setor(),
                               coordena=setores_coordenados(), historico=carteira.historico_carteira(g.con, cnpj),
                               hist_situacao=carteira.historico_situacao(g.con, cnpj),
                               tarefas_hist=tarefas.listar(g.con, agora().date(), empresa=cnpj, historico=True)
                               if not e["ativa"] else [], status_t=tarefas.STATUS,
                               documento=carteira.formata_documento(cnpj),
                               bancos_l=bancos_extrato.da_empresa(g.con, cnpj) if pode_departamento("CONTABIL") else [],
                               bancos_hist=bancos_extrato.historico(g.con, cnpj) if pode_departamento("CONTABIL") else [],
                               bancos_sug=bancos_extrato.sugestoes(g.con, cnpj, agora().date())
                               if e["ativa"] and pode_bancos(cnpj) else [],
                               pode_bancos=bool(e["ativa"]) and pode_bancos(cnpj), ve_bancos=pode_departamento("CONTABIL"),
                               pend_ficha=pendencias_fiscal.listar(g.con, g.usuario, "TODAS", empresa=cnpj,
                                                                   historico=not e["ativa"])
                               if pode_departamento("FISCAL") or pode_departamento("CONTABIL") else [],
                               pode_responder_p=lambda p: pendencias_fiscal.pode_responder(p, g.usuario),
                               pode_cancelar_p=lambda p: pendencias_fiscal.pode_cancelar(p, g.usuario),
                               **_contexto_retif(retificacoes.da_empresa(g.con, cnpj, so_abertas=False)),
                               lucros_lotes=lucros.lotes(g.con, cnpj) if pode_departamento("CONTABIL") else [],
                               matriz=g.con.execute("SELECT cnpj, nome FROM empresas WHERE cnpj LIKE ? AND cnpj <> ? "
                                                    "ORDER BY cnpj", (carteira.doc_real(cnpj)[:8] + "%", cnpj)).fetchall()
                               if len(carteira.doc_real(cnpj)) == 14 else [])

    # ---------------------------------------------------------------- distribuição de lucros (26/11/2026)
    def exigir_contabil(motivo: str) -> None:
        if not pode_departamento("CONTABIL"):
            negar(motivo)

    # Carteira nas telas de trabalho por empresa (02/12/2026, decisão do usuário): colaborador só vê e abre as empresas
    # que estão com ele na carteira do setor; Admin e coordenador do setor veem todas (com filtro "Só minhas").
    def empresas_do_setor(dep: str, so_minhas: bool = False) -> list:
        sql = (f"SELECT e.cnpj, e.nome, e.apelido, e.codigo FROM empresas e WHERE e.ativa = 1 "
               f"AND e.{carteira.SETORES[dep][0]} = 1")
        args: list = []
        if so_minhas or not ve_setor_inteiro(dep):
            sql += (" AND EXISTS (SELECT 1 FROM carteira k WHERE k.empresa = e.cnpj AND k.departamento = ? "
                    "AND k.usuario_id = ?)")
            args += [dep, g.usuario["id"]]
        return g.con.execute(sql + " ORDER BY COALESCE(NULLIF(e.apelido, ''), e.nome) COLLATE NOCASE", args).fetchall()

    def pode_empresa(dep: str, cnpj: str) -> bool:
        if ve_setor_inteiro(dep):
            return True
        return g.con.execute(   # colaborador: só empresa ATIVA da própria carteira (desativada = histórico)
            "SELECT 1 FROM carteira k JOIN empresas e ON e.cnpj = k.empresa WHERE k.empresa = ? AND k.departamento = ? "
            "AND k.usuario_id = ? AND e.ativa = 1", (cnpj, dep, g.usuario["id"])).fetchone() is not None

    def exigir_empresa(dep: str, cnpj: str, motivo: str) -> None:
        if not pode_empresa(dep, cnpj):
            negar(f"{motivo}: empresa {cnpj} fora da carteira",
                  "Esta empresa não está na sua carteira. Peça ao Admin ou ao coordenador do setor para incluí-la.")

    # ---------------------------------------------------------------- Chat interno (26/11/2026)
    pasta_chat = pasta_dados / "chat"
    con0 = db.conectar(caminho_db)
    try:
        chat.remover_canais(con0)      # canais retirados em 04/12/2026 (pedido do usuário)
    finally:
        con0.close()

    def conv_ou_404(cid: int):
        c = chat.conversa(g.con, cid)
        if c is None:
            abort(404)
        return c

    def erro_json(msg: str, status: int = 400):
        return {"erro": msg}, status

    def url_foto_grupo(gid: int) -> Optional[str]:
        """URL da foto do grupo com a versão (mtime) para o navegador não usar a antiga."""
        f = chat.foto_grupo(pasta_chat, gid)
        return f"/chat/grupo/{gid}/foto?v={int(f.stat().st_mtime)}" if f else None

    @app.get("/chat")
    def chat_tela():
        registrar_aba("Chat")
        return render_template("chat.html", abrir=request.args.get("c", type=int))

    @app.get("/chat/api/conversas")
    def chat_lista_api():
        sup = request.args.get("supervisao") == "1" and eh_admin()
        on = app.extensions["presenca"].online(agora()) | {g.usuario["id"]}
        pessoas = [{"id": p["id"], "nome": p["nome"], "setor": chat._dep(p), "online": p["id"] in on}
                   for p in g.con.execute("SELECT id, nome, departamento, perfil FROM usuarios WHERE ativo = 1 AND "
                                          "excluido_em IS NULL AND id <> ? ORDER BY nome COLLATE NOCASE",
                                          (g.usuario["id"],))]
        conversas = chat.lista(g.con, g.usuario, on, supervisao=sup)
        for c in conversas:
            if c["tipo"] == "GRUPO":
                c["foto"] = url_foto_grupo(c["id"])
        return {"conversas": conversas, "pessoas": pessoas}

    @app.get("/chat/api/c/<int:cid>")
    def chat_conversa_api(cid: int):
        c = conv_ou_404(cid)
        nivel = chat.acesso(g.con, g.usuario, c)
        if not nivel:
            return erro_json("Você não participa desta conversa.", 403)
        depois, antes = request.args.get("depois", 0, type=int), request.args.get("antes", type=int)
        if nivel == "SUPERVISAO" and not depois and not antes:
            chave = f"conv-{cid}"
            vistas = session.get("chat_sup", {})
            momento = agora()
            ultima = vistas.get(chave)
            if not ultima or momento - dt.datetime.fromisoformat(ultima) > ABA_INTERVALO:
                registrar(auth.CHAT_SUPERVISAO, detalhe=f"Admin abriu a conversa nº {cid} ({c['tipo']}) para supervisão")
                vistas[chave] = momento.isoformat(timespec="seconds")
                session["chat_sup"] = vistas
        on = app.extensions["presenca"].online(agora())
        info = {"id": c["id"], "tipo": c["tipo"], "nome": c["nome"] or "", "acesso": nivel,
                "pode_escrever": chat.pode_escrever(g.con, g.usuario, c),
                "membros": [{"id": m["id"], "nome": m["nome"], "setor": chat._dep(m), "online": m["id"] in on}
                            for m in chat.membros(g.con, c)]}
        if c["tipo"] == "GRUPO":
            info["foto"] = url_foto_grupo(c["id"])
        if c["tipo"] == "DIRETA":
            outros = [m for m in info["membros"] if m["id"] != g.usuario["id"]]
            info["nome"] = outros[0]["nome"] if nivel == "MEMBRO" and outros else \
                " × ".join(m["nome"] for m in info["membros"])
        return {"conversa": info, "mensagens": chat.mensagens(g.con, g.usuario, c, depois, antes),
                "leitura": chat.leitura_direta(g.con, g.usuario, c) if nivel == "MEMBRO" else None}

    @app.post("/chat/api/c/<int:cid>/lida")
    def chat_lida(cid: int):
        c = conv_ou_404(cid)
        chat.marcar_lida(g.con, g.usuario, c, request.form.get("ate", 0, type=int))
        return {"ok": True}

    @app.post("/chat/api/c/<int:cid>/enviar")
    def chat_enviar(cid: int):
        c = conv_ou_404(cid)
        arquivos = [(f.filename or "", f.read()) for f in request.files.getlist("arquivos") if f.filename]
        try:
            mid = chat.enviar(g.con, g.usuario, c, request.form.get("texto", ""), request.form.get("responde_a", type=int),
                              arquivos, pasta_chat, agora())
        except chat.ErroChat as exc:
            return erro_json(str(exc))
        return {"id": mid}

    @app.post("/chat/api/m/<int:mid>/<acao>")
    def chat_mensagem_acao(mid: int, acao: str):
        try:
            if acao == "editar":
                chat.editar(g.con, g.usuario, mid, request.form.get("texto", ""), agora())
            elif acao == "apagar":
                chat.apagar(g.con, g.usuario, mid, agora())
            elif acao == "reagir":
                chat.reagir(g.con, g.usuario, mid, request.form.get("emoji", ""), agora())
            else:
                abort(404)
        except chat.ErroChat as exc:
            return erro_json(str(exc))
        return {"ok": True}

    @app.post("/chat/api/direta")
    def chat_direta():
        try:
            cid = chat.direta(g.con, g.usuario, request.form.get("usuario_id", 0, type=int), agora())
        except chat.ErroChat as exc:
            return erro_json(str(exc))
        return {"id": cid}

    @app.get("/chat/api/grupo/<int:gid>")
    def chat_grupo_ver(gid: int):
        c = conv_ou_404(gid)
        return {"id": c["id"], "nome": c["nome"], "so_admin_escreve": bool(c["so_admin_escreve"]),
                "membros": [m["id"] for m in chat.membros(g.con, c)]}

    @app.post("/chat/api/grupo")
    def chat_grupo_salvar():
        try:
            gid = chat.salvar_grupo(g.con, g.usuario, request.form.get("id", type=int), request.form.get("nome", ""),
                                    request.form.getlist("membros"), request.form.get("so_admin") == "1", agora())
        except chat.ErroChat as exc:
            return erro_json(str(exc))
        registrar(auth.USUARIO, detalhe=f"Salvou o grupo do chat nº {gid} ({request.form.get('nome', '').strip()})")
        return {"id": gid}

    @app.get("/chat/grupo/<int:gid>/foto")
    def chat_grupo_foto(gid: int):
        """Foto do grupo: membros e Admin (mesma regra de acesso da conversa)."""
        c = conv_ou_404(gid)
        if c["tipo"] != "GRUPO" or not chat.acesso(g.con, g.usuario, c):
            abort(404)
        f = chat.foto_grupo(pasta_chat, gid)
        if f is None:
            abort(404)
        resp = send_file(f, max_age=0)
        resp.headers["Cache-Control"] = "private, max-age=31536000" if request.args.get("v") else "private, no-cache"
        return resp

    @app.post("/chat/api/grupo/<int:gid>/foto")
    def chat_grupo_foto_salvar(gid: int):
        """Envia/troca (arquivo 'foto') ou remove (remover=1) a foto do grupo. Só o Admin (ENDPOINTS_ADMIN)."""
        c = conv_ou_404(gid)
        arq = request.files.get("foto")
        remover = request.form.get("remover") == "1"
        try:
            if remover:
                chat.salvar_foto_grupo(g.con, g.usuario, gid, "", None, pasta_chat)
            else:
                if arq is None or not arq.filename:
                    raise chat.ErroChat("Escolha uma imagem.")
                conteudo = arq.read(chat.FOTO_LIMITE + 1)
                chat.salvar_foto_grupo(g.con, g.usuario, gid, arq.filename, conteudo, pasta_chat)
        except chat.ErroChat as exc:
            return erro_json(str(exc))
        registrar(auth.USUARIO, detalhe=f"{'Removeu' if remover else 'Trocou'} a foto do grupo do chat nº {gid} "
                                        f"({c['nome'] or ''})")
        return {"ok": True, "foto": url_foto_grupo(gid)}

    @app.get("/chat/api/novidades")
    def chat_novidades():
        return chat.novidades(g.con, g.usuario, request.args.get("desde", 0, type=int))

    @app.get("/chat/api/busca")
    def chat_busca():
        return chat.busca(g.con, g.usuario, request.args.get("q", ""))

    @app.get("/chat/anexo/<int:aid>")
    def chat_anexo(aid: int):
        a = chat.anexo(g.con, g.usuario, aid)
        if a is None:
            abort(404)
        caminho = (pasta_chat / a["caminho"]).resolve()
        if pasta_chat.resolve() not in caminho.parents or not caminho.exists():
            abort(404)
        inline = a["tipo"] in ("imagem", "pdf") and request.args.get("baixar") != "1"
        return send_file(caminho, as_attachment=not inline, download_name=a["nome"])

    # ---------------------------------------------------------------- Central de Ajuda e POPs (26/11/2026)
    def contexto_pops() -> dict:
        return {"setores_p": pops.SETORES, "sistemas_p": pops.SISTEMAS, "periodos_p": pops.PERIODICIDADES,
                "situacoes_p": pops.SITUACOES}

    @app.get("/pops")
    def pops_lista():
        registrar_aba("Ajuda / POPs")
        f = {k: (request.args.get(k) or "").strip() for k in ("q", "setor", "sistema", "situacao", "tela")}
        lista = pops.buscar(g.con, g.usuario, f["q"], f["setor"], f["sistema"], f["situacao"])
        if f["tela"]:
            ids = {p["id"] for p in pops.da_tela(g.con, g.usuario, f["tela"])}
            lista = [p for p in lista if p["id"] in ids]
        vis = pops.setores_visiveis(g.usuario)
        return render_template("pops.html", lista=lista, filtros=f, setores_vis=vis or list(pops.SETORES),
                               **contexto_pops())

    @app.get("/pops/<int:pid>")
    def pop_ver(pid: int):
        p = pops.pop(g.con, pid)
        if p is None:
            abort(404)
        if not pops.pode_ver(g.usuario, p):
            negar(f"POP {p['codigo']} de outro setor")
        registrar_aba(f"POP {p['codigo']}")
        return render_template("pop.html", p=p, itens=pops.itens, links=pops.links(p["links"]),
                               versoes=pops.versoes(g.con, pid) if eh_admin() else [], **contexto_pops())

    @app.get("/pops/novo")
    def pop_novo():
        return render_template("pop_form.html", p=None, form=session.pop("form_pop", None), **contexto_pops())

    @app.get("/pops/<int:pid>/editar")
    def pop_editar(pid: int):
        p = pops.pop(g.con, pid)
        if p is None:
            abort(404)
        return render_template("pop_form.html", p=p, form=session.pop("form_pop", None), **contexto_pops())

    @app.post("/pops/salvar")
    def pop_salvar():
        pid = request.form.get("id", type=int)
        campos = {k: request.form.get(k, "") for k in pops.CAMPOS}
        try:
            novo = pops.salvar(g.con, pid, campos, g.usuario["nome"], request.form.get("motivo", ""), agora())
        except pops.ErroPOP as exc:
            flash(str(exc), "erro")
            session["form_pop"] = campos
            return redirect(url_for("pop_editar", pid=pid) if pid else url_for("pop_novo"))
        registrar(auth.USUARIO, detalhe=f"{'Alterou' if pid else 'Criou'} o POP {campos['codigo'].upper()}")
        flash("POP salvo.", "sucesso")
        return redirect(url_for("pop_ver", pid=novo))

    @app.get("/pops/<int:pid>/versao/<int:v>")
    def pop_versao(pid: int, v: int):
        p = pops.pop(g.con, pid)
        d = pops.versao(g.con, pid, v) if p else None
        if d is None:
            abort(404)
        return render_template("pop.html", p=d, antiga=True, pid=pid, itens=pops.itens, links=pops.links(d["links"]),
                               versoes=pops.versoes(g.con, pid), **contexto_pops())

    # ---------------------------------------------------------------- NF de Serviços e Faturas (26/11/2026)
    def lote_nf_ou_404(lid: int):
        exigir_contabil("NF de Serviços")
        lt = nf_servicos.lote(g.con, lid)
        if lt is None:
            abort(404)
        exigir_empresa("CONTABIL", lt["empresa"], "NF de Serviços")
        return lt

    @app.get("/contabil/nf")
    def nf_lotes():
        exigir_contabil("NF de Serviços")
        registrar_aba("NF de Serviços")
        todas = ve_setor_inteiro("CONTABIL")
        so_minhas = todas and request.args.get("minhas") == "1"
        empresas = empresas_do_setor("CONTABIL", so_minhas)
        filtro = None if todas and not so_minhas else g.usuario["id"]
        hoje = agora().date().replace(day=1) - dt.timedelta(days=1)
        return render_template("nf_lotes.html", lotes=nf_servicos.lotes(g.con, usuario_id=filtro), empresas=empresas,
                               ve_todas=todas, so_minhas=so_minhas,
                               comp_padrao=f"{hoje:%Y-%m}", reais=lucros.reais, comp_br=lucros.comp_br)

    @app.post("/contabil/nf")
    def nf_abrir():
        exigir_contabil("NF de Serviços")
        exigir_empresa("CONTABIL", request.form.get("empresa", ""), "Abrir lote de NF de Serviços")
        try:
            lid = nf_servicos.abrir_lote(g.con, request.form.get("empresa", ""), request.form.get("competencia", ""),
                                         g.usuario["nome"], agora())
        except nf_servicos.ErroNF as exc:
            flash(str(exc), "erro")
            return redirect(url_for("nf_lotes"))
        return redirect(url_for("nf_lote", lid=lid))

    @app.get("/contabil/nf/<int:lid>")
    def nf_lote(lid: int):
        lt = lote_nf_ou_404(lid)
        nf_servicos.garantir_plano(g.con, lt["empresa"], pasta_base, g.usuario["nome"])
        contas = nf_servicos.contas_padrao(g.con, lt["empresa"])
        ls = nf_servicos.linhas(g.con, lid)
        sts = {r["id"]: nf_servicos.situacao(g.con, lt, r, contas) for r in ls}
        plano = {c["codigo"]: c for c in nf_servicos.contas_analiticas(g.con, lt["empresa"])}
        return render_template("nf_lote.html", lt=lt, linhas=ls, sts=sts, contas=contas, plano=plano,
                               plano_info=lucros.plano_info(g.con, lt["empresa"]), rotulos=nf_servicos.CONTAS_NF,
                               ret=nf_servicos.RET, rot_ret=nf_servicos.ROTULO_RET, reais=lucros.reais,
                               comp_br=lucros.comp_br, fmt=nf_servicos.fmt_valor,
                               assin={r["id"]: nf_servicos.assinatura(r) for r in ls},
                               versao_contas=nf_servicos.versao_contas(g.con, lt["empresa"]),
                               processando=sum(s["tipo"] == "processando" for s in sts.values()),
                               razao=nf_servicos.razao_info(g.con, lt["empresa"]),
                               ocr_ok=nf_servicos.nf_extrator.tesseract() is not None)

    @app.post("/contabil/nf/<int:lid>/arquivos")
    def nf_enviar(lid: int):
        lt = lote_nf_ou_404(lid)
        arqs = [(f.filename or "", f.read()) for f in request.files.getlist("arquivos") if f.filename]
        r = nf_servicos.adicionar_arquivos(g.con, lid, arqs, pasta_dados / "nf", g.usuario["nome"], agora())
        registrar(auth.EMPRESA, detalhe=f"NF de Serviços lote nº {lid} ({carteira.formata_documento(lt['empresa'])}): "
                                        f"{r['novos']} arquivo(s) enviado(s)")
        if sincrono:
            leitor_nf.processar_fila()
        else:
            leitor_nf.acordar()
        partes = [f"{r['novos']} arquivo(s) na fila de leitura"] + \
            ([f"{r['repetidos']} repetido(s) ignorado(s)"] if r["repetidos"] else []) + \
            ([f"{r['recusados']} recusado(s) (só PDF ou XML)"] if r["recusados"] else [])
        flash("; ".join(partes) + ".", "sucesso" if r["novos"] else "aviso")
        return redirect(url_for("nf_lote", lid=lid))

    @app.post("/contabil/nf/<int:lid>/linha")
    def nf_linha_nova(lid: int):
        lote_nf_ou_404(lid)
        nf_servicos.linha_manual(g.con, lid, g.usuario["nome"], agora())
        return redirect(url_for("nf_lote", lid=lid) + "#grade")

    @app.post("/contabil/nf/<int:lid>/linha/<int:linha_id>/excluir")
    def nf_linha_excluir(lid: int, linha_id: int):
        lote_nf_ou_404(lid)
        nf_servicos.excluir_linha(g.con, lid, linha_id)
        flash("Linha excluída do lote.", "sucesso")
        return redirect(url_for("nf_lote", lid=lid) + "#grade")

    @app.post("/contabil/nf/<int:lid>/salvar")
    def nf_salvar(lid: int):
        lt = lote_nf_ou_404(lid)
        res = nf_servicos.salvar_grade(g.con, lid, request.form, g.usuario["nome"], agora())
        n = res["salvas"]
        if res["conflitos"]:
            registrar(auth.EMPRESA, detalhe=f"Conflito ao salvar o lote de NF nº {lid}: {len(res['conflitos'])} linha(s) "
                                            "alterada(s) antes por outra pessoa (não sobrescritas)")
            flash(f"{n} linha(s) gravada(s). {len(res['conflitos'])} linha(s) NÃO foram gravadas porque outra pessoa "
                  "as alterou depois que você abriu a grade (os valores dela estão na tela agora; refaça só o que "
                  "for preciso): " + " | ".join(res["conflitos"][:6]) + (" …" if len(res["conflitos"]) > 6 else ""),
                  "erro")
            if request.form.get("exportar"):
                flash("A exportação não foi feita por causa do conflito. Confira e exporte de novo.", "erro")
            return redirect(url_for("nf_lote", lid=lid) + "#grade")
        if request.form.get("exportar"):
            try:
                r = nf_servicos.exportar(g.con, lid, g.usuario["nome"], agora())
            except nf_servicos.ErroNF as exc:
                flash(f"Grade salva, mas a exportação não foi feita ({len(exc.erros)} pendência(s)): "
                      + " | ".join(exc.erros[:6]) + (" …" if len(exc.erros) > 6 else ""), "erro")
                return redirect(url_for("nf_lote", lid=lid) + "#grade")
            registrar(auth.EMPRESA, detalhe=f"Exportou o lote de NF de Serviços nº {lid} "
                                            f"({carteira.formata_documento(lt['empresa'])}, {r['linhas']} NF, "
                                            f"{lucros.reais(r['total'])})")
            flash(f"Exportado: {r['linhas']} documento(s), {r['lancamentos']} linha(s) de lançamento, "
                  f"{lucros.reais(r['total'])}. Baixe o lanctos.txt abaixo.", "sucesso")
        else:
            flash(f"Grade salva ({n} linha(s)).", "sucesso")
        return redirect(url_for("nf_lote", lid=lid) + "#grade")

    @app.post("/contabil/nf/<int:lid>/contas")
    def nf_contas(lid: int):
        lt = lote_nf_ou_404(lid)
        try:
            nf_servicos.salvar_contas(g.con, lt["empresa"], request.form, g.usuario["nome"], agora())
        except nf_servicos.ErroNF as exc:
            for m in exc.erros:
                flash(m, "erro")
        else:
            flash("Contas de retenção e histórico salvos para a empresa.", "sucesso")
        return redirect(url_for("nf_lote", lid=lid))

    def importar_razao_enviado(empresa: str, onde: str, dica: str) -> None:
        """Razão do ERP enviado (lote de NF ou ficha da empresa) -> lancamentos_contabeis da empresa."""
        a = request.files.get("razao")
        try:
            if not a or not a.filename:
                raise nf_servicos.ErroNF("Escolha o arquivo do Razão.")
            achados = nf_servicos.ler_razao(empresa, a.filename, a.read(), pasta_dados / "tmp_razao")
            g.con.execute("BEGIN IMMEDIATE")
            try:
                s = nf_servicos.gravar_razao(g.con, empresa, achados)
                g.con.execute("COMMIT")
            except Exception:
                g.con.execute("ROLLBACK")
                raise
        except nf_servicos.ErroNF as exc:
            for m in exc.erros:
                flash(m, "erro")
        except Exception as exc:     # planilha ilegível
            flash(f"Não foi possível ler o Razão: {exc}", "erro")
        else:
            resumo = (f"{s['novos']} novos, {s['atualizados']} atualizados, {s['mantidos']} já existentes"
                      + (f", {s['bloqueados']} em competência fechada (ignorados)" if s.get("bloqueados") else ""))
            registrar(auth.EMPRESA, detalhe=f"{onde}: Razão {a.filename} ({carteira.formata_documento(empresa)}) "
                                            f"importado: {resumo}")
            flash(f"Razão importado ({s.get('periodo') or 'período não informado'}): {resumo}. {dica}", "sucesso")

    @app.post("/contabil/nf/<int:lid>/razao")
    def nf_razao(lid: int):
        lt = lote_nf_ou_404(lid)
        importar_razao_enviado(lt["empresa"], f"NF de Serviços lote nº {lid}",
                               "Use \"Completar campos vazios\" para aplicar as sugestões às linhas já lidas.")
        return redirect(url_for("nf_lote", lid=lid))

    @app.post("/empresas/<cnpj>/razao")
    def empresa_razao(cnpj: str):
        exigir_contabil("Razão da empresa")
        if carteira.empresa(g.con, cnpj) is None:
            abort(404)
        exigir_empresa("CONTABIL", cnpj, "Razão da empresa")
        importar_razao_enviado(cnpj, "Ficha da empresa",
                               "Os lotes de NF de Serviços desta empresa passam a sugerir a conta de despesa "
                               "(nos lotes já abertos, use \"Completar campos vazios\").")
        return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#razao")

    @app.post("/contabil/nf/<int:lid>/completar")
    def nf_completar(lid: int):
        lt = lote_nf_ou_404(lid)
        s = nf_servicos.completar_lote(g.con, lid, pasta_base, g.usuario["nome"], agora())
        registrar(auth.EMPRESA, detalhe=f"NF de Serviços lote nº {lid} ({carteira.formata_documento(lt['empresa'])}): "
                                        f"completou campos vazios {s}")
        flash(f"Campos vazios completados: {s['bruto']} valor(es) bruto(s) lido(s) do documento, "
              f"{s['bruto_liquido']} pelo valor líquido (marcados para conferir), {s['debito']} conta(s) de débito e "
              f"{s['credito']} conta(s) de crédito sugerida(s). Nada que já estava preenchido foi alterado.", "sucesso")
        return redirect(url_for("nf_lote", lid=lid) + "#grade")

    @app.get("/contabil/nf/<int:lid>/lanctos.txt")
    def nf_lanctos(lid: int):
        lt = lote_nf_ou_404(lid)
        if not lt["lanctos"]:
            abort(404)
        registrar(auth.EMPRESA, detalhe=f"Baixou o lanctos.txt do lote de NF de Serviços nº {lid}")
        return send_file(io.BytesIO(lt["lanctos"]), mimetype="text/plain", as_attachment=True,
                         download_name="lanctos.txt")

    @app.get("/contabil/nf/<int:lid>/arquivo/<int:linha_id>")
    def nf_arquivo(lid: int, linha_id: int):
        lote_nf_ou_404(lid)
        r = g.con.execute("SELECT * FROM nf_linhas WHERE id = ? AND lote_id = ?", (linha_id, lid)).fetchone()
        if r is None or not r["arquivo_nome"]:
            abort(404)
        ext = Path(r["arquivo_nome"]).suffix.lower()
        caminho = pasta_dados / "nf" / str(lid) / f"{linha_id}{ext}"
        if not caminho.exists():
            abort(404)
        return send_file(caminho, mimetype="application/pdf" if ext == ".pdf" else "text/plain",
                         as_attachment=ext != ".pdf", download_name=r["arquivo_nome"])

    @app.post("/empresas/<cnpj>/socios")
    def socio_salvar(cnpj: str):
        exigir_contabil("cadastro de sócios")
        if carteira.empresa(g.con, cnpj) is None:
            abort(404)
        exigir_empresa("CONTABIL", cnpj, "Cadastro de sócios")
        campos = {k: request.form.get(k, "") for k in ("id", "nome", "documento", "participacao", "ativo")}
        try:
            sid = lucros.salvar_socio(g.con, cnpj, campos, g.usuario["nome"], agora())
        except lucros.ErroLucros as exc:
            flash(str(exc), "erro")
            return redirect(url_for("empresa_ficha", cnpj=cnpj, socio=campos["id"] or None) + "#socios")
        registrar(auth.EMPRESA, detalhe=f"{'Alterou' if campos['id'] else 'Cadastrou'} o sócio nº {sid} "
                                        f"({campos['nome'].strip()}) de {carteira.formata_documento(cnpj)}")
        soma = lucros.soma_participacoes(lucros.socios(g.con, cnpj))
        flash("Sócio salvo." + ("" if abs(soma - 100) < 0.0001 else
                                f" Atenção: as participações dos sócios ativos somam {soma:.2f}%."),
              "sucesso" if abs(soma - 100) < 0.0001 else "aviso")
        return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#socios")

    @app.post("/empresas/<cnpj>/lucros-contas")
    def lucros_contas_salvar(cnpj: str):
        exigir_contabil("contas da distribuição de lucros")
        if carteira.empresa(g.con, cnpj) is None:
            abort(404)
        exigir_empresa("CONTABIL", cnpj, "Contas da distribuição de lucros")
        try:
            lucros.salvar_contas(g.con, cnpj, request.form, g.usuario["nome"], agora())
        except lucros.ErroLucros as exc:
            for m in exc.erros:
                flash(m, "erro")
        else:
            registrar(auth.EMPRESA, detalhe=f"Alterou as contas da distribuição de lucros de "
                                            f"{carteira.formata_documento(cnpj)}")
            flash("Contas da distribuição de lucros salvas.", "sucesso")
        return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#socios")

    @app.post("/empresas/<cnpj>/plano")
    def plano_carregar(cnpj: str):
        exigir_contabil("plano de contas")
        if carteira.empresa(g.con, cnpj) is None:
            abort(404)
        exigir_empresa("CONTABIL", cnpj, "Plano de contas")
        arq = request.files.get("balancete")
        if arq is None or not arq.filename:
            flash("Escolha o arquivo do balancete (ou plano de contas) exportado do ERP.", "erro")
            return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#plano")
        nome = Path(arq.filename).name
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / ("plano" + Path(nome).suffix.lower())
            arq.save(caminho)
            achados = [a for a in leitores.identificar(caminho) if a.tipo == "BALANCETE"]
        if not achados:
            flash("Não encontrei um balancete/plano de contas do ERP neste arquivo (precisa das colunas Código "
                  "e Classificação).", "erro")
            return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#plano")
        cab = achados[0].cabecalho
        doc_arq = util.so_digitos(getattr(cab, "cnpj", "") or "")
        if doc_arq and doc_arq not in (carteira.doc_real(cnpj), cnpj):
            flash(f"O arquivo é de outra empresa (CNPJ {carteira.formata_documento(doc_arq)}).", "erro")
            return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#plano")
        n = lucros.carregar_plano(g.con, cnpj, achados[0].dados, nome, g.usuario["nome"], agora())
        registrar(auth.EMPRESA, detalhe=f"Carregou o plano de contas de {carteira.formata_documento(cnpj)} "
                                        f"({n} contas, arquivo {nome})")
        flash(f"Plano de contas carregado: {n} contas.", "sucesso")
        return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#plano")

    @app.get("/contabil/lucros/dados")
    def lucros_dados():
        exigir_contabil("distribuição de lucros")
        empresa = request.args.get("empresa", "")
        if carteira.empresa(g.con, empresa) is None:
            abort(404)
        exigir_empresa("CONTABIL", empresa, "Distribuição de lucros")
        return lucros.dados_tela(g.con, empresa)

    @app.post("/contabil/lucros/exportar")
    def lucros_exportar():
        exigir_contabil("exportação da distribuição de lucros")
        try:
            p = json.loads(request.form.get("dados") or "{}")
            if isinstance(p, dict) and p.get("empresa"):
                exigir_empresa("CONTABIL", str(p["empresa"]), "Exportação da distribuição de lucros")
            d = lucros.validar(g.con, p)
            if d["anterior"] and not p.get("reexportar"):
                a = d["anterior"]
                return {"confirmar": f"Esta competência já foi exportada em {data_br(a['criado_em'])} por "
                                     f"{a['criado_por']}. Exportar de novo?", "avisos": d["avisos"]}
            did = lucros.salvar(g.con, d, g.usuario["nome"], agora())
        except (ValueError, TypeError):
            return {"erros": ["Dados inválidos. Recarregue a página."]}, 400
        except lucros.ErroLucros as exc:
            return {"erros": exc.erros}
        registrar(auth.EMPRESA, detalhe=f"Exportou a distribuição de lucros nº {did} de "
                                        f"{carteira.formata_documento(d['empresa'])} ({lucros.comp_br(d['competencia'])}, "
                                        f"{lucros.reais(d['total'])})")
        return {"url": url_for("lucros_ver", did=did)}

    def distribuicao_ou_404(did: int):
        exigir_contabil("distribuição de lucros")
        d = lucros.distribuicao(g.con, did)
        if d is None:
            abort(404)
        if d.get("empresa"):
            exigir_empresa("CONTABIL", d["empresa"], "Distribuição de lucros")
        return d

    @app.get("/contabil/lucros/<int:did>")
    def lucros_ver(did: int):
        d = distribuicao_ou_404(did)
        _csv, fora = lucros.gerar_reinf(d)
        e = carteira.empresa(g.con, d["empresa"])
        return render_template("lucros_resultado.html", d=d, linhas=lucros.lancamentos(d), fora=fora,
                               eventos_l=lucros.eventos(g.con, did), acoes_ev=lucros.ACOES_EV,
                               situacoes_l=lucros.SITUACOES_LOTE, pode_marcar=bool(e and e["ativa"]),
                               volta=de_seguro(request.args.get("de")),
                               reinf_comp=lucros.competencia_reinf(dt.date.fromisoformat(d["data_pagamento"])),
                               reais=lucros.reais, comp_br=lucros.comp_br,
                               descr=lambda c: lucros.descricao_conta(g.con, d["empresa"], c) if c else "")

    @app.post("/contabil/lucros/<int:did>/importacao")
    def lucros_importacao(did: int):
        """Registro de 'importado no ERP' (04/12/2026): lanctos.txt na Contabilidade, CSV da Reinf no Escrita."""
        d = distribuicao_ou_404(did)
        e = carteira.empresa(g.con, d["empresa"])
        if not e or not e["ativa"]:
            negar(f"distribuição de lucros {did} de empresa desativada")
        acao = request.form.get("acao", "")
        try:
            msg = _transacao(lambda: lucros.marcar_importacao(g.con, did, acao, g.usuario["nome"], agora())
                             + lucros.concluir_etapa_se_pronto(g.con, d["empresa"], d["competencia"], g.usuario,
                                                               agora()))
        except lucros.ErroLucros as exc:
            flash("; ".join(exc.erros), "erro")
        else:
            registrar(auth.EMPRESA, detalhe=f"Distribuição de lucros nº {did} de "
                                            f"{carteira.formata_documento(d['empresa'])}: {msg}")
            flash(msg, "sucesso")
        return redirect(de_seguro(request.form.get("volta")) or url_for("lucros_ver", did=did))

    @app.post("/contabil/lucros/<int:did>/descartar")
    def lucros_descartar(did: int):
        d = distribuicao_ou_404(did)
        e = carteira.empresa(g.con, d["empresa"])
        if not e or not e["ativa"]:
            negar(f"distribuição de lucros {did} de empresa desativada")
        try:
            _transacao(lambda: lucros.descartar(g.con, did, request.form.get("motivo", ""), g.usuario["nome"], agora()))
        except lucros.ErroLucros as exc:
            flash("; ".join(exc.erros), "erro")
        else:
            registrar(auth.EMPRESA, detalhe=f"Descartou a distribuição de lucros nº {did} de "
                                            f"{carteira.formata_documento(d['empresa'])}")
            flash("Lote descartado (fica no histórico).", "sucesso")
        return redirect(url_for("lucros_ver", did=did))

    @app.get("/contabil/lucros/<int:did>/lanctos.txt")
    def lucros_lanctos(did: int):
        d = distribuicao_ou_404(did)
        registrar(auth.EMPRESA, detalhe=f"Baixou o lanctos.txt da distribuição de lucros nº {did}")
        return send_file(io.BytesIO(d["lanctos"]), mimetype="text/plain", as_attachment=True,
                         download_name="lanctos.txt")

    @app.get("/contabil/lucros/<int:did>/reinf.csv")
    def lucros_reinf(did: int):
        d = distribuicao_ou_404(did)
        if not d["reinf"]:
            abort(404)
        registrar(auth.EMPRESA, detalhe=f"Baixou o CSV da Reinf da distribuição de lucros nº {did}")
        return send_file(io.BytesIO(d["reinf"]), mimetype="text/csv", as_attachment=True,
                         download_name=f"rendimentos_isentos_{d['competencia']}.csv")

    @app.post("/empresas/<cnpj>")
    def empresa_salvar(cnpj: str):
        if carteira.empresa(g.con, cnpj) is None:
            abort(404)
        setores = {d: request.form.get(f"setor_{d}") == "1" for d in carteira.SETORES}
        try:
            carteira.atualizar_ficha(g.con, cnpj, request.form.get("regime", ""), setores, agora())
        except carteira.ErroCarteira as exc:
            flash(str(exc), "erro")
        else:
            regime = carteira.REGIMES.get(request.form.get("regime", ""), "não informado")
            atende = ", ".join(d for d, v in setores.items() if v) or "nenhum setor"
            registrar(auth.EMPRESA, detalhe=f"Alterou a ficha de {carteira.formata_documento(cnpj)}: regime {regime}, "
                                            f"setores {atende}")
            flash("Ficha atualizada.", "sucesso")
            completar_tarefas()
        return redirect(url_for("empresa_ficha", cnpj=cnpj))

    # Empresas desativadas (02/12/2026, pedido do usuário): só o Admin desativa/reativa (ENDPOINTS_ADMIN).
    # Ficha da desativada é só consulta: nenhuma alteração por estas rotas até reativar.
    EDICAO_FICHA = {"empresa_salvar", "empresa_razao", "socio_salvar", "lucros_contas_salvar", "plano_carregar",
                    "empresa_perfil_fiscal", "empresa_obrigacao_ajuste", "empresa_banco_salvar",
                    "empresa_banco_situacao"}

    @app.before_request
    def ficha_desativada_somente_leitura():
        if request.method != "POST" or request.endpoint not in EDICAO_FICHA or g.get("usuario") is None:
            return None
        cnpj = (request.view_args or {}).get("cnpj", "")
        r = g.con.execute("SELECT ativa FROM empresas WHERE cnpj = ?", (cnpj,)).fetchone()
        if r is None or r["ativa"]:
            return None
        flash("Empresa desativada: a ficha é só para consulta. Reative a empresa para alterar.", "erro")
        return redirect(url_for("empresa_ficha", cnpj=cnpj))

    @app.post("/empresas/<cnpj>/desativar")
    def empresa_desativar(cnpj: str):
        e = carteira.empresa(g.con, cnpj)
        if e is None:
            abort(404)
        motivo = request.form.get("motivo", "")
        try:
            n = carteira.desativar(g.con, cnpj, motivo, g.nome, agora())
        except carteira.ErroCarteira as exc:
            flash(str(exc), "erro")
            return redirect(url_for("empresa_ficha", cnpj=cnpj))
        motivo = " ".join(motivo.split())[:carteira.MOTIVO_MAX]
        registrar(auth.EMPRESA, detalhe=f"Desativou {e['apelido'] or e['nome']} ({carteira.formata_documento(cnpj)}); "
                                        f"{n} tarefa(s) aberta(s) arquivada(s)" + (f". Motivo: {motivo}" if motivo else ""))
        flash(f"{e['apelido'] or e['nome']} desativada. {n} tarefa(s) aberta(s) arquivada(s); o histórico fica na aba "
              "Desativadas.", "sucesso")
        return redirect(url_for("empresas_lista", situacao="DESATIVADAS"))

    @app.post("/empresas/<cnpj>/reativar")
    def empresa_reativar(cnpj: str):
        e = carteira.empresa(g.con, cnpj)
        if e is None:
            abort(404)
        try:
            n = carteira.reativar(g.con, cnpj, g.nome, agora())
        except carteira.ErroCarteira as exc:
            flash(str(exc), "erro")
            return redirect(url_for("empresa_ficha", cnpj=cnpj))
        registrar(auth.EMPRESA, detalhe=f"Reativou {e['apelido'] or e['nome']} ({carteira.formata_documento(cnpj)}); "
                                        f"{n} tarefa(s) desarquivada(s)")
        flash(f"{e['apelido'] or e['nome']} reativada. {n} tarefa(s) voltaram às listas.", "sucesso")
        completar_tarefas()
        return redirect(url_for("empresa_ficha", cnpj=cnpj))

    @app.post("/empresas/<cnpj>/perfil-fiscal")
    def empresa_perfil_fiscal(cnpj: str):
        e = carteira.empresa(g.con, cnpj)
        if e is None:
            abort(404)
        if not pode_coordenar("FISCAL"):
            negar("perfil fiscal da empresa")
        try:
            perfil_fiscal.salvar_perfil(g.con, cnpj, request.form.get("uf", ""), request.form.get("municipio", ""),
                                        request.form.getlist("caracteristicas"))
        except perfil_fiscal.ErroPerfil as exc:
            flash(str(exc), "erro")
        else:
            novo = carteira.empresa(g.con, cnpj)
            cars = ", ".join(perfil_fiscal.CARACTERISTICAS[c] for c in perfil_fiscal.caracteristicas_de(novo)) or "nenhuma"
            registrar(auth.EMPRESA, detalhe=f"Alterou o perfil fiscal de {carteira.formata_documento(cnpj)}: "
                                            f"{novo['municipio'] or '-'}/{novo['uf'] or '-'}; {cars}")
            flash("Perfil fiscal salvo. Vale para as tarefas geradas a partir de agora.", "sucesso")
            completar_tarefas()
        return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#obrigacoes-fiscais")

    @app.post("/empresas/<cnpj>/obrigacoes/<int:mid>")
    def empresa_obrigacao_ajuste(cnpj: str, mid: int):
        m = g.con.execute("SELECT * FROM modelos_obrigacao WHERE id = ?", (mid,)).fetchone()
        if carteira.empresa(g.con, cnpj) is None or m is None:
            abort(404)
        if not pode_coordenar(m["departamento"]):
            negar(f"ajuste da obrigação {m['nome']}")
        modo = request.form.get("modo", "")
        try:
            perfil_fiscal.salvar_ajuste(g.con, cnpj, mid, modo, request.form.get("motivo", ""),
                                        request.form.get("dia_proprio", ""), g.nome, agora())
        except perfil_fiscal.ErroPerfil as exc:
            flash(str(exc), "erro")
        else:
            rot = {"PERFIL": "seguir o perfil", **{k: v.lower() for k, v in perfil_fiscal.MODOS.items()}}.get(modo, modo)
            registrar(auth.EMPRESA, detalhe=f"Obrigação {m['nome']} em {carteira.formata_documento(cnpj)}: {rot}"
                                            + (f" ({request.form.get('motivo', '').strip()[:120]})" if modo != "PERFIL" else ""))
            flash(f"{m['nome']}: {rot}. Vale para as tarefas geradas a partir de agora.", "sucesso")
            completar_tarefas()
        return redirect(url_for("empresa_ficha", cnpj=cnpj) + "#obrigacoes-fiscais")

    @app.post("/carteira/atribuir")
    def carteira_atribuir():
        dep = request.form.get("departamento", "")
        cnpjs = request.form.getlist("empresas")
        voltar_para = destino_seguro(request.form.get("voltar") or url_for("empresas_lista"))
        if dep not in carteira.SETORES or not pode_coordenar(dep):
            negar(f"carteira do setor {dep}")
        uid = request.form.get("usuario_id", type=int)
        if not cnpjs:
            flash("Marque as empresas.", "erro")
            return redirect(voltar_para)
        try:
            n = carteira.definir_responsavel(g.con, cnpjs, dep, uid, g.nome, agora())
        except carteira.ErroCarteira as exc:
            flash(str(exc), "erro")
            return redirect(voltar_para)
        quem = g.con.execute("SELECT nome FROM usuarios WHERE id = ?", (uid,)).fetchone() if uid else None
        alvo = quem["nome"] if quem else "ninguém (responsável removido)"
        if n:
            amostra = cnpjs[0] if len(cnpjs) == 1 else f"{len(cnpjs)} empresas marcadas"
            registrar(auth.EMPRESA, detalhe=f"Carteira {dep}: {n} empresa(s) para {alvo} ({amostra})")
        ignoradas = len(cnpjs) - n
        flash(f"Carteira {dep}: {n} empresa(s) atualizada(s) para {alvo}."
              + (f" {ignoradas} sem alteração (já era o responsável ou o setor não atende a empresa)." if ignoradas else ""),
              "sucesso" if n else "aviso")
        return redirect(voltar_para)

    @app.post("/carteira/transferir")
    def carteira_transferir():
        dep = request.form.get("departamento", "")
        if dep not in carteira.SETORES or not pode_coordenar(dep):
            negar(f"carteira do setor {dep}")
        de_id, para_id = request.form.get("de", type=int), request.form.get("para", type=int)
        try:
            if not de_id or not para_id:
                raise carteira.ErroCarteira("Escolha de quem e para quem.")
            n = carteira.transferir_carteira(g.con, dep, de_id, para_id, g.nome, agora())
        except carteira.ErroCarteira as exc:
            flash(str(exc), "erro")
        else:
            nomes = {r["id"]: r["nome"] for r in g.con.execute("SELECT id, nome FROM usuarios WHERE id IN (?, ?)",
                                                                (de_id, para_id))}
            registrar(auth.EMPRESA, detalhe=f"Transferiu a carteira {dep} de {nomes.get(de_id)} para "
                                            f"{nomes.get(para_id)} ({n} empresas)")
            flash(f"{n} empresa(s) transferida(s).", "sucesso")
        return redirect(url_for("empresas_lista"))

    @app.post("/empresas/importar")
    def empresas_importar():
        def ler(campo):
            a = request.files.get(campo)
            if not a or not a.filename:
                return None
            if not a.filename.lower().endswith((".xls", ".xlsx")):
                raise carteira.ErroCarteira(f"{Path(a.filename).name}: envie o relatório em .xls ou .xlsx.")
            return a.read()
        try:
            geral = ler("geral")
            por_regime = {r: c for r in carteira.REGIMES if (c := ler(f"regime_{r}")) is not None}
            dados_cad = ler("dados")        # relatório "Empresas" (dados cadastrais): UF e município (30/11/2026)
            if geral is None and not por_regime and dados_cad is None:
                raise carteira.ErroCarteira("Envie pelo menos um dos relatórios do ERP.")
            s = carteira.importar_relatorios(g.con, geral, por_regime, agora()) if (geral or por_regime) else None
            uf = None
            if dados_cad is not None:
                try:
                    uf = fiscal_carga.carregar_empresas(g.con, dados_cad)
                except Exception as exc:   # noqa: BLE001 - relatório errado: mensagem clara, nada gravado pela metade
                    raise carteira.ErroCarteira("Não consegui ler o relatório de dados cadastrais (Empresas). Confira se "
                                                f"é o relatório 'Empresas' do ERP. Detalhe: {exc}") from None
        except carteira.ErroCarteira as exc:
            flash(str(exc), "erro")
            return redirect(url_for("empresas_lista"))
        completar_tarefas()
        if s:
            registrar(auth.EMPRESA, detalhe=f"Importou empresas do ERP: {s['novas']} novas, {s['atualizadas']} "
                                            f"atualizadas, {s['com_regime']} com regime"
                                            + (f" (relatórios de regime: {', '.join(por_regime)})" if por_regime else ""))
            flash(f"{s['lidas']} empresa(s) lidas: {s['novas']} novas, {s['atualizadas']} atualizadas, {s['com_regime']} "
                  f"com regime definido." + (f" {s['fora_do_relatorio']} empresa(s) ativa(s) não constam no relatório "
                                             "geral (nada foi desativado)." if s["fora_do_relatorio"] else "")
                  + (f" {s['desativadas_no_relatorio']} empresa(s) desativada(s) constam no relatório e continuam "
                     "desativadas (a importação não reativa)." if s.get("desativadas_no_relatorio") else ""), "sucesso")
        if uf:
            registrar(auth.EMPRESA, detalhe=f"Importou UF/município do ERP: {uf['com_uf']} empresas, "
                                            f"{uf['caracteristicas']} com características sugeridas, "
                                            f"{uf['sem_correspondencia']} sem correspondência")
            flash(f"Dados cadastrais: {uf['com_uf']} empresa(s) com UF e município atualizados"
                  + (f", {uf['caracteristicas']} com características fiscais sugeridas (confira na ficha)"
                     if uf["caracteristicas"] else "")
                  + (f". {uf['sem_correspondencia']} empresa(s) do sistema não estão no relatório." if uf["sem_correspondencia"]
                     else "."), "sucesso")
        return redirect(url_for("empresas_lista"))

    @app.get("/obrigacoes")
    def modelos_lista():
        registrar_aba("Obrigações")
        dep = request.args.get("departamento", "")
        if dep not in carteira.SETORES:
            dep = (g.usuario["departamento"] if g.usuario["departamento"] in carteira.SETORES else "FISCAL")
        editar = request.args.get("editar", type=int)
        lista = carteira.modelos(g.con, dep)
        contagem = {r["regime"] or "": r["n"] for r in g.con.execute(
            f"SELECT regime, COUNT(*) n FROM empresas WHERE ativa = 1 AND {carteira.SETORES[dep][0]} = 1 GROUP BY regime")}
        return render_template("obrigacoes.html", dep=dep, lista=lista, editar=editar,
                               m_ed=next((m for m in lista if m["id"] == editar), None),
                               etapas_texto=etapas.texto_do_modelo(g.con, editar) if editar else "",
                               qtd_etapas={r["modelo_id"]: r["n"] for r in g.con.execute(
                                   "SELECT modelo_id, COUNT(*) n FROM modelo_etapas GROUP BY modelo_id")},
                               deps={d["codigo"]: d for d in gestao.departamentos(g.con)}, setores=carteira.SETORES,
                               regimes=carteira.REGIMES, periodicidades=carteira.PERIODICIDADES,
                               nao_util=carteira.DIA_NAO_UTIL, pode=pode_coordenar(dep), contagem=contagem,
                               descrever_prazo=perfil_fiscal.descrever_vencimento, form=session.pop("form_modelo", None),
                               tipos_prazo=perfil_fiscal.TIPOS_PRAZO, esferas=perfil_fiscal.ESFERAS,
                               papeis=perfil_fiscal.PAPEIS,
                               caracteristicas=perfil_fiscal.CARACTERISTICAS, comp_br=tarefas.comp_br,
                               comp=tarefas.competencia_em_trabalho(g.con, agora().date()))

    @app.get("/obrigacoes/previa")
    def modelos_previa():
        dep = request.args.get("departamento", "")
        if dep not in carteira.SETORES:
            abort(404)
        if not pode_coordenar(dep):
            negar(f"prévia das obrigações do setor {dep}")
        try:
            comp = tarefas.validar_competencia(request.args.get("competencia")
                                               or tarefas.competencia_em_trabalho(g.con, agora().date()))
        except tarefas.ErroTarefa as exc:
            flash(str(exc), "erro")
            return redirect(url_for("modelos_lista", departamento=dep))
        registrar_aba(f"Prévia das obrigações {dep}")
        return render_template("obrigacoes_previa.html", dep=dep, p=perfil_fiscal.previa(g.con, dep, comp),
                               deps={d["codigo"]: d for d in gestao.departamentos(g.con)}, comp_br=tarefas.comp_br,
                               caracteristicas=perfil_fiscal.CARACTERISTICAS, regimes=carteira.REGIMES)

    @app.post("/obrigacoes/salvar")
    def modelo_salvar():
        dep = request.form.get("departamento", "")
        if dep not in carteira.SETORES or not pode_coordenar(dep):
            negar(f"obrigações do setor {dep}")
        mid = request.form.get("id", type=int)
        campos = {k: request.form.get(k, "") for k in carteira.CAMPOS_MODELO}
        campos["regimes"] = request.form.getlist("regimes")
        campos["libera_setores"] = request.form.get("libera_setores") == "1"
        campos["aguarda_fiscal"] = request.form.get("aguarda_fiscal") == "1"
        campos["revisao_opcional"] = request.form.get("revisao_opcional") == "1"
        for k in ("tipo_prazo", "esfera", "locais", "exceto_locais", "exige", "vigencia_inicio", "vigencia_fim",
                  "margem_dias", "nota", "papel"):
            campos[k] = request.form.get(k, "")
        campos["condicional"] = request.form.get("condicional") == "1"
        campos["a_confirmar"] = request.form.get("a_confirmar") == "1"
        if dep == "FISCAL":   # alerta de retificação (04/12/2026)
            campos["retificacao"] = request.form.get("retificacao", "")
        texto_etapas = request.form.get("etapas", "")
        try:
            lista_etapas = etapas.ler_texto(texto_etapas)
            g.con.execute("BEGIN IMMEDIATE")
            try:
                mid_salvo = carteira.salvar_modelo(g.con, mid, campos, g.nome, agora())
                etapas.salvar_do_modelo(g.con, mid_salvo, lista_etapas)
                etapas.completar_abertas(g.con, mid_salvo)
                g.con.execute("COMMIT")
            except Exception:
                g.con.execute("ROLLBACK")
                raise
        except (carteira.ErroCarteira, etapas.ErroEtapa) as exc:
            flash(str(exc), "erro")
            session["form_modelo"] = dict(campos, regimes=campos["regimes"], etapas=texto_etapas)
            return redirect(url_for("modelos_lista", departamento=dep, **({"editar": mid} if mid else {})))
        registrar(auth.OBRIGACAO, detalhe=f"{'Alterou' if mid else 'Criou'} a obrigação {campos['nome'].strip()} ({dep})")
        completar_tarefas()
        flash("Obrigação salva.", "sucesso")
        return redirect(url_for("modelos_lista", departamento=dep))

    @app.post("/obrigacoes/<int:mid>/alternar")
    def modelo_alternar(mid: int):
        m = g.con.execute("SELECT * FROM modelos_obrigacao WHERE id = ?", (mid,)).fetchone()
        if m is None:
            abort(404)
        if not pode_coordenar(m["departamento"]):
            negar(f"obrigações do setor {m['departamento']}")
        g.con.execute("UPDATE modelos_obrigacao SET ativo = 1 - ativo, atualizado_em = ?, atualizado_por = ? WHERE id = ?",
                      (db.agora_txt(agora()), g.nome, mid))
        if not m["ativo"]:
            completar_tarefas()
        registrar(auth.OBRIGACAO, detalhe=f"{'Desativou' if m['ativo'] else 'Reativou'} a obrigação {m['nome']} "
                                          f"({m['departamento']})")
        return redirect(url_for("modelos_lista", departamento=m["departamento"]))

    @app.get("/obrigacoes/planilha.xlsx")
    def modelos_planilha():
        dep = request.args.get("departamento", "")
        dados = carteira.planilha_modelos(g.con, dep if dep in carteira.SETORES else None)
        registrar(auth.OBRIGACAO, detalhe=f"Baixou a planilha de obrigações ({dep or 'todos os setores'})")
        return send_file(io.BytesIO(dados), as_attachment=True, max_age=0,
                         download_name=f"Obrigacoes_{dep or 'todos'}_{agora():%Y%m%d}.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.post("/obrigacoes/importar")
    def modelos_importar():
        permitidos = setores_coordenados()
        if not permitidos:
            negar("importar obrigações")
        a = request.files.get("planilha")
        dep = request.form.get("departamento", "")
        try:
            if not a or not a.filename.lower().endswith(".xlsx"):
                raise carteira.ErroCarteira("Envie a planilha de obrigações (.xlsx) baixada pelo sistema.")
            s = carteira.importar_planilha_modelos(g.con, a.read(), g.nome, permitidos, agora())
        except carteira.ErroCarteira as exc:
            flash(str(exc), "erro")
        else:
            completar_tarefas()
            registrar(auth.OBRIGACAO, detalhe=f"Importou planilha de obrigações: {s['novas']} novas, "
                                              f"{s['atualizadas']} atualizadas")
            flash(f"Obrigações importadas: {s['novas']} novas, {s['atualizadas']} atualizadas.", "sucesso")
        return redirect(url_for("modelos_lista", **({"departamento": dep} if dep in carteira.SETORES else {})))

    # ------------------------------------------------------------------ v2.1 etapa 2: tarefas por empresa/competência
    def _texto(v) -> str:
        return util.norm_txt(v or "")

    ORDENS_TAREFAS = {
        "prazo": ("Prazo", lambda t: (t["prazo"] is None, t["prazo"] or "", _texto(t["apelido"] or t["empresa_nome"]))),
        "empresa": ("Empresa", lambda t: (_texto(t["apelido"] or t["empresa_nome"]), t["prazo"] or "9999")),
        "obrigacao": ("Obrigação", lambda t: (_texto(t["obrigacao"]), t["prazo"] or "9999",
                                              _texto(t["apelido"] or t["empresa_nome"]))),
    }
    # chave da caixa (tarefas.minhas), rótulo do filtro, título da seção, destaque de alerta
    FILTROS_MINHAS = [
        ("devolvidas", "Devolvidas", "Devolvidas para você (corrigir e reenviar)", True),
        ("atrasadas", "Atrasadas", "Atrasadas", True),
        ("hoje", "Vencem hoje", "Vencem hoje", False),
        ("semana", "Próximos 7 dias", "Próximos 7 dias", False),
        ("revisar", "Para revisar", "Aguardando revisão no seu setor", False),
        ("em_revisao", "Minhas em revisão", "Suas tarefas em revisão", False),
        ("depois", "Mais adiante", "Mais adiante / sem prazo", False),
    ]

    @app.get("/tarefas")
    def minhas_tarefas():
        registrar_aba("Minhas tarefas")
        hoje = agora().date()
        caixas = tarefas.minhas(g.con, g.usuario, hoje)
        # filtros rápidos (?ver=) e ordenação (?ordem=), só no servidor (CSP sem script embutido)
        ver = request.args.get("ver", "")
        ver = ver if ver in caixas else ""
        ordem = request.args.get("ordem", "")
        ordem = ordem if ordem in ORDENS_TAREFAS else "prazo"
        for chave in caixas:
            caixas[chave] = sorted(caixas[chave], key=ORDENS_TAREFAS[ordem][1])
        return render_template("minhas_tarefas.html", caixas=caixas, comp=tarefas.competencia_em_trabalho(g.con, hoje),
                               deps={d["codigo"]: d for d in gestao.departamentos(g.con)}, status_t=tarefas.STATUS,
                               comp_br=tarefas.comp_br, ver=ver, ordem=ordem, ordens=ORDENS_TAREFAS,
                               filtros=FILTROS_MINHAS, pode_etapas=etapas.pode_mexer,
                               pend_minhas=[p for p in pendencias_fiscal.listar(g.con, g.usuario)
                                            if pendencias_fiscal.pode_responder(p, g.usuario)
                                            or g.usuario["id"] in (p["solicitante_id"], p["tarefa_resp_id"])],
                               **_contexto_retif(retificacoes.abertas_visiveis(g.con, g.usuario)))

    @app.get("/<setor>/calculos")
    def calculos(setor: str):
        """Central de calculadoras do setor (cálculo no navegador, static/calculos.js; nada é gravado)."""
        dep = setor.upper()
        if setor != setor.lower() or dep not in ABAS_CALCULOS:
            abort(404)
        if not pode_departamento(dep):
            negar(f"Cálculos do setor {dep}")
        registrar_aba(f"Cálculos {dep}")
        abas = ABAS_CALCULOS[dep]
        aba = request.args.get("aba", "")
        empresas_lucros = empresas_do_setor("CONTABIL") if dep == "CONTABIL" else []   # só as da carteira
        # Escala 5x2 (DP): só destaca os feriados NACIONAIS na projeção mensal (não muda a conta, como na planilha)
        feriados_nacionais = {r["data"]: r["descricao"] for r in g.con.execute(
            "SELECT data, descricao FROM feriados WHERE uf = '' AND municipio = '' ORDER BY data")} if dep == "DP" else {}
        return render_template("calculos.html", abas=abas, setor=setor, dep=dep, empresas_lucros=empresas_lucros,
                               empresa_lucros=request.args.get("empresa", ""),
                               comp_lucros=request.args.get("comp", "") if re.fullmatch(r"\d{4}-\d{2}",
                                                                                         request.args.get("comp", "")) else "", feriados_nacionais=feriados_nacionais,
                               dep_nome={d["codigo"]: d for d in gestao.departamentos(g.con)}[dep]["nome"],
                               danfe_limites={"notas": danfe_lote.MAX_NOTAS, "itens": danfe_lote.MAX_ITENS},
                               abas_visiveis=[k for k, _ in abas], aba=aba if aba in dict(abas) else abas[0][0])

    @app.post("/<setor>/calculos/excel")
    def calculos_excel(setor: str):
        """Excel das calculadoras "de planilha": recebe as tabelas já calculadas no navegador e só monta o .xlsx."""
        dep = setor.upper()
        if setor != setor.lower() or dep not in ABAS_CALCULOS:
            abort(404)
        if not pode_departamento(dep):
            negar(f"Exportar cálculo do setor {dep}")
        try:
            dados = json.loads(request.form.get("dados") or "{}")
            conteudo = trab.executar(calc_excel.gerar, dados)
        except (ValueError, TypeError) as exc:
            msg = str(exc) if isinstance(exc, calc_excel.ErroExportacao) else "Dados inválidos. Recarregue a página."
            return {"erros": [msg]}, 400
        return send_file(io.BytesIO(conteudo), as_attachment=True, download_name=calc_excel.nome_arquivo(dados),
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    def exigir_fiscal(motivo: str) -> None:
        if not pode_departamento("FISCAL"):
            negar(motivo)

    @app.post("/fiscal/confronto/previa")
    def confronto_previa():
        exigir_fiscal("prévia do confronto NF-e")
        try:
            f = request.files.get("arquivo")
            config = json.loads(request.form.get("config") or "{}")
            if f is None or not isinstance(config, dict):
                raise confronto_nfe.ErroConfronto("Selecione um arquivo e sua configuração.")
            conteudo = f.read(confronto_nfe.MAX_ARQUIVO + 1)
            if len(conteudo) > confronto_nfe.MAX_ARQUIVO:
                raise confronto_nfe.ErroConfronto("Limite por arquivo: 10 MB.")
            if Path(f.filename or "").suffix.lower() == ".txt":
                return {"sped": True, "colunas": [], "amostra": [], "folhas": []}
            cols, linhas, folhas, _ = confronto_nfe.tabela(conteudo, f.filename or "", config)
            return {"sped": False, "colunas": cols,
                    "amostra": [[str(c)[:200] for c in r] for r in linhas[:5]], "folhas": folhas}
        except (ValueError, TypeError, UnicodeError) as exc:
            msg = str(exc) if isinstance(exc, confronto_nfe.ErroConfronto) else "Arquivo ou configuração inválida."
            return {"erros": [msg]}, 400

    def processar_confronto():
        exigir_fiscal("confronto de NF-e")
        configs = json.loads(request.form.get("configs") or "[]")
        enviados = request.files.getlist("arquivos")
        xmls = request.files.getlist("xmls")
        if len(enviados) + len(xmls) > confronto_nfe.MAX_ARQUIVOS:
            raise confronto_nfe.ErroConfronto("Limite de 16 arquivos.")
        arquivos = [(Path(f.filename or "arquivo").name[:150], f.read(confronto_nfe.MAX_ARQUIVO + 1)) for f in enviados]
        anexos = [(Path(f.filename or "arquivo").name[:150], f.read(confronto_nfe.MAX_ARQUIVO + 1)) for f in xmls]

        def buscar_local(empresa, documentos):
            return participantes_nfe.buscar_locais(g.con, empresa, documentos,
                                                    ler_historico=pode_empresa("CONTABIL", empresa))

        buscar_publico = cadastro_publico_nfe.buscar if app.config.get("CONFRONTO_CONSULTA_PUBLICA", not app.testing) else None
        if request.form.get("modo") == "automatico":
            return confronto_nfe.executar_automatico(arquivos, anexos=anexos, buscar_local=buscar_local,
                                                     buscar_publico=buscar_publico)
        return confronto_nfe.executar(arquivos, configs, request.form.get("competencia", ""), request.form.get("cnpj", ""),
                                      anexos=anexos, buscar_local=buscar_local, buscar_publico=buscar_publico)

    @app.post("/fiscal/confronto/executar")
    def confronto_executar():
        try:
            return processar_confronto()
        except (ValueError, TypeError, UnicodeError) as exc:
            msg = str(exc) if isinstance(exc, confronto_nfe.ErroConfronto) else "Configuração inválida."
            return {"erros": [msg]}, 400

    @app.post("/fiscal/confronto/excel")
    def confronto_excel():
        try:
            resultado = processar_confronto()  # recalcula a partir dos arquivos, não aceita resultados do navegador
            conteudo = trab.executar(confronto_nfe.excel, resultado)
        except (ValueError, TypeError, UnicodeError) as exc:
            msg = str(exc) if isinstance(exc, confronto_nfe.ErroConfronto) else "Configuração inválida."
            return {"erros": [msg]}, 400
        return send_file(io.BytesIO(conteudo), as_attachment=True,
                         download_name=f"Confronto_NFe_{resultado['competencia']}.xlsx",
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.post("/fiscal/confronto/word")
    def confronto_word():
        try:
            resultado = processar_confronto()
        except (ValueError, TypeError, UnicodeError) as exc:
            msg = str(exc) if isinstance(exc, confronto_nfe.ErroConfronto) else "Configuração inválida."
            return {"erros": [msg]}, 400
        conteudo, nome = trab.executar(confronto_nfe_word.gerar, resultado)
        resposta = send_file(conteudo, as_attachment=True, download_name=nome,
                             mimetype=confronto_nfe_word.MIMETYPE)
        resposta.cache_control.no_store = True
        resposta.cache_control.private = True
        return resposta

    # ------------------------------------------------------------------ DANFE em lote (Fiscal; nada é gravado)
    def danfe_enviados():
        exigir_fiscal("DANFE em lote")
        enviados = request.files.getlist("arquivos")
        if len(enviados) > danfe_lote.MAX_ENVIADOS:
            raise danfe_lote.ErroDanfe(f"Limite: {danfe_lote.MAX_ENVIADOS} arquivos por envio (use um .zip).")
        return danfe_lote.analisar([(f.filename or "arquivo", f.read(danfe_lote.MAX_TOTAL + 1)) for f in enviados])

    @app.post("/fiscal/danfe/analisar")
    def danfe_analisar():
        """Confere os XMLs (sem gerar PDF) e devolve a lista para a tela."""
        try:
            return danfe_lote.publico(danfe_enviados())
        except danfe_lote.ErroDanfe as exc:
            return {"erros": [str(exc)]}, 400

    @app.post("/fiscal/danfe/<formato>")
    def danfe_baixar(formato: str):
        """Gera os DANFEs dos XMLs reenviados (ZIP com um PDF por nota ou PDF único) e devolve o arquivo."""
        if formato not in {"zip", "pdf"}:
            abort(404)
        try:
            conteudo, nome, tipo, falhas = danfe_lote.gerar(danfe_enviados(), formato, executar=trab.executar)
        except danfe_lote.ErroDanfe as exc:
            return {"erros": [str(exc)]}, 400
        resposta = send_file(io.BytesIO(conteudo), as_attachment=True, download_name=nome, mimetype=tipo)
        resposta.headers["X-Danfe-Falhas"] = str(falhas)
        resposta.cache_control.no_store = True
        resposta.cache_control.private = True
        return resposta

    @app.get("/fiscal/mva/historico")
    def mva_historico():
        """Histórico de MVA ajustado da calculadora ICMS-ST por NF (compartilhado pelo Fiscal)."""
        exigir_fiscal("histórico de MVA")
        return {"itens": historico_mva.listar(g.con, request.args.get("busca", ""))}

    @app.post("/fiscal/mva/historico")
    def mva_historico_salvar():
        exigir_fiscal("gravar histórico de MVA")
        try:
            dados = json.loads(request.form.get("dados") or "{}")
            hid = historico_mva.salvar(g.con, dados if isinstance(dados, dict) else {}, g.usuario, agora())
        except historico_mva.ErroMVA as exc:
            return {"erros": [str(exc)]}, 400
        except (ValueError, TypeError):
            return {"erros": ["Dados inválidos. Recarregue a página."]}, 400
        return {"id": hid, "itens": historico_mva.listar(g.con)}

    @app.get("/tarefas/setor/<dep>")
    def tarefas_setor(dep: str):
        if dep not in carteira.SETORES:
            abort(404)
        if not pode_departamento(dep):
            negar(f"tarefas do setor {dep}")
        registrar_aba(f"Tarefas {dep}")
        hoje = agora().date()
        f = {k: (request.args.get(k) or "").strip() for k in ("competencia", "responsavel", "status", "situacao",
                                                              "busca", "visao")}
        try:
            f["competencia"] = tarefas.validar_competencia(f["competencia"]) if f["competencia"] \
                else tarefas.competencia_em_trabalho(g.con, hoje)
        except tarefas.ErroTarefa:
            f["competencia"] = tarefas.competencia_em_trabalho(g.con, hoje)
        f["visao"] = f["visao"] if f["visao"] in ("matriz", "lista") else "lista"
        so_minhas = not ve_setor_inteiro(dep)
        if so_minhas:   # colaborador: só as empresas sob sua responsabilidade (a fila de revisão fica em Minhas tarefas)
            f["responsavel"] = str(g.usuario["id"])
        lista = tarefas.listar(g.con, hoje, dep, f["competencia"], f["responsavel"], f["status"], f["busca"],
                               f["situacao"])
        comps = [r["competencia"] for r in g.con.execute(
            "SELECT DISTINCT competencia FROM tarefas WHERE departamento = ? ORDER BY competencia DESC", (dep,))]
        if f["competencia"] not in comps:
            comps.insert(0, f["competencia"])
        return render_template("tarefas_setor.html", dep=dep, deps={d["codigo"]: d for d in gestao.departamentos(g.con)},
                               lista=lista, filtros=f, comps=comps, pessoas=pessoas_do_setor()[dep],
                               status_t=tarefas.STATUS, comp_br=tarefas.comp_br,
                               matriz=tarefas.matriz(lista) if f["visao"] == "matriz" else None,
                               so_minhas=so_minhas,
                               ind=None if so_minhas else next((i for i in tarefas.indicadores(g.con, f["competencia"], hoje)
                                                                 if i["departamento"] == dep), None))

    @app.get("/tarefas/<int:tid>")
    def tarefa_ver(tid: int):
        hoje = agora().date()
        t = tarefas.tarefa(g.con, tid, hoje)
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t):
            negar(f"tarefa {tid}")
        return render_template("tarefa.html", t=t, eventos=tarefas.eventos(g.con, tid), acoes_t=tarefas.ACOES,
                               comprov=comprovantes.da_tarefa(g.con, tid), dias_guarda=comprovantes.DIAS_GUARDA,
                               expira_logo=(hoje + dt.timedelta(days=tarefas.AVISO_EXPIRA)).isoformat(),
                               acoes=tarefas.acoes_possiveis(t, g.usuario, pode_coordenar(t["departamento"]))
                               if t["empresa_ativa"] else [],
                               liberadoras=tarefas.liberadoras(g.con, t) if t["exibir_dependencia_fiscal"] else [],
                               etapas_l=etapas.da_tarefa(g.con, t),
                               pode_etapas=bool(t["empresa_ativa"]) and etapas.pode_mexer(t, g.usuario),
                               pops_etapa=pops.por_etapa(g.con, g.usuario, incluir_rascunhos=True),
                               pops_rascunhos={r['id'] for r in g.con.execute("SELECT id FROM pops WHERE situacao = 'RASCUNHO'")},
                               norm=util.norm_txt,
                               situacoes_e=etapas.SITUACOES, setores_e=etapas.SETORES_AGUARDA,
                               deps={d["codigo"]: d for d in gestao.departamentos(g.con)}, status_t=tarefas.STATUS,
                               comp_br=tarefas.comp_br, doc=carteira.formata_documento(t["empresa"]),
                               pend_abertas=pendencias_fiscal.abertas_por_etapa(g.con, tid)
                               if t["departamento"] == "CONTABIL" else {},
                               pend_ultimas=pendencias_fiscal.ultima_encerrada_por_etapa(g.con, tid)
                               if t["departamento"] == "CONTABIL" else {},
                               pend_empresa=pendencias_fiscal.listar(g.con, g.usuario, "TODAS", t["competencia"],
                                                                      t["empresa"])
                               if t["departamento"] == "FISCAL" and t["papel"] == "FECHAMENTO" else [],
                               pode_cancelar_p=lambda p: pendencias_fiscal.pode_cancelar(p, g.usuario),
                               pode_responder_p=lambda p: pendencias_fiscal.pode_responder(p, g.usuario),
                               pend_eventos=lambda pid: pendencias_fiscal.eventos(g.con, pid),
                               **_contexto_bancos(t), **_contexto_retif(retificacoes.da_empresa(g.con, t["empresa"])),
                               retif_etapa=retificacoes.ultima_por_etapa(g.con, tid) if t["departamento"] == "FISCAL"
                               else {},
                               pode_sinalizar=retificacoes.pode_sinalizar(g.con, t, g.usuario),
                               comps_retif=retificacoes.competencias(t["competencia"]),
                               lucros_e=lucros.lotes(g.con, t["empresa"], t["competencia"])
                               if t["departamento"] == "CONTABIL" else [],
                               lucros_faltam=lucros.pendencias_importacao(g.con, t["empresa"], t["competencia"])
                               if t["departamento"] == "CONTABIL" else [],
                               pode_lucros_e=bool(t["empresa_ativa"]) and pode_departamento("CONTABIL"))

    def _contexto_retif(lista) -> dict:
        """Alerta de retificação do Fiscal (04/12/2026): lista + permissões para os templates."""
        return {"retif_l": lista, "tributos_r": retificacoes.TRIBUTOS, "reais_r": retificacoes.reais,
                "pode_ciencia_r": lambda r: retificacoes.pode_ciencia(r, g.usuario),
                "pode_cancelar_r": lambda r: retificacoes.pode_cancelar(r, g.usuario),
                "retif_eventos": lambda rid: retificacoes.eventos(g.con, rid), "acoes_ev_r": retificacoes.ACOES_EV}

    def _contexto_bancos(t) -> dict:
        """Controle por banco (03/12/2026): lista de cada etapa marcada [Bancos] e sugestões do plano."""
        com_bancos = [r for r in g.con.execute("SELECT * FROM tarefa_etapas WHERE tarefa_id = ? AND bancos = 1",
                                               (t["id"],))]
        if not com_bancos:
            return {"bancos_e": {}, "bancos_sug": [], "pode_bancos": False}
        pode = bool(t["empresa_ativa"]) and pode_bancos(t["empresa"])
        return {"bancos_e": {r["id"]: bancos_extrato.da_etapa(g.con, r, t["empresa"]) for r in com_bancos},
                "bancos_sug": bancos_extrato.sugestoes(g.con, t["empresa"], agora().date()) if pode else [],
                "pode_bancos": pode, "situacoes_b": bancos_extrato.SITUACOES}

    @app.post("/tarefas/<int:tid>/acao")
    def tarefa_acao(tid: int):
        hoje = agora().date()
        t = tarefas.tarefa(g.con, tid, hoje)
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t, editar=True):
            negar(f"tarefa {tid}")
        acao = request.form.get("acao", "")
        try:
            msg = tarefas.executar(g.con, tid, acao, g.usuario, pode_coordenar(t["departamento"]),
                                   request.form.get("texto", ""), agora(), hoje)
        except tarefas.ErroTarefa as exc:
            flash(str(exc), "erro")
        else:
            rotulo = {"NAO_APLICA": "Marcou como não se aplica", "VOLTAR_APLICA": "Desfez o não se aplica de",
                      "INICIAR": "Iniciou", "ENVIAR": "Enviou para revisão", "CONCLUIR": "Concluiu (sem revisão)", "ASSUMIR": "Assumiu a revisão de",
                      "APROVAR": "Aprovou", "DEVOLVER": "Devolveu", "REABRIR": "Reabriu", "COMENTAR": "Comentou em"}
            registrar(auth.TAREFA, detalhe=f"{rotulo.get(acao, acao)} {t['obrigacao']} – {t['apelido'] or t['empresa_nome']}"
                                           f" ({tarefas.comp_br(t['competencia'])})"
                                           + (f": {request.form.get('texto', '').strip()[:120]}"
                                              if acao in ("DEVOLVER", "COMENTAR") else ""))
            flash(msg, "sucesso")
        return redirect(destino_seguro(request.form.get("voltar") or url_for("tarefa_ver", tid=tid, de=de_seguro(request.form.get("de")))))

    # ------------------------------------------------------------------ agenda de vencimentos (30/11/2026)
    def _filtros_agenda():
        deps_ok = [d for d in carteira.SETORES if pode_departamento(d)]
        if not deps_ok:
            negar("agenda de vencimentos")
        dep = request.values.get("setor") or (g.usuario["departamento"] if g.usuario["departamento"] in deps_ok
                                               else deps_ok[0])
        if dep not in deps_ok:
            negar(f"agenda do setor {dep}")
        todas = ve_setor_inteiro(dep)
        quem = request.values.get("quem") or ("todas" if eh_admin() else "minhas")
        if not todas or quem not in ("todas", "minhas"):
            quem = "minhas"
        periodo = request.values.get("periodo") if request.values.get("periodo") in agenda.PERIODOS else "7"
        return deps_ok, dep, todas, quem, periodo

    # ---------------------------------------------------------------- Análise (04/12/2026, só Admin: ENDPOINTS_ADMIN)
    LIMITE_ANALISE = 30 * 1024 * 1024     # decisão do usuário: 30 MB por envio

    def filtros_analise() -> dict:
        a = request.args
        return analise.normalizar_filtros(g.con, {"empresas": a.getlist("empresa"), "de": a.get("de", ""),
                                                  "ate": a.get("ate", ""), "fontes": a.getlist("fonte"),
                                                  "conta": a.get("conta", "")})

    @app.get("/analise")
    def analise_tela():
        registrar_aba("Análise")
        return render_template("analise.html", ativas=carteira.empresas(g.con),
                               com_dados=analise.empresas_com_dados(g.con), competencias=analise.competencias(g.con),
                               fontes=analise.FONTES, naturezas=analise.NATUREZAS,
                               importacoes=analise.importacoes(g.con), bancos=analise.contas_bancarias(g.con),
                               campos_mapa=analise_leitores.CAMPOS_MAPA, limite_mb=LIMITE_ANALISE // (1024 * 1024))

    @app.post("/analise/importar")
    def analise_importar():
        """Um arquivo por requisição (a tela envia em sequência e mostra o progresso)."""
        empresa = request.form.get("empresa", "")
        e = carteira.empresa(g.con, empresa)
        if e is None or not e["ativa"]:
            return {"status": "erro", "erro": "Escolha uma empresa ativa."}, 400
        arq = request.files.get("arquivo")
        if not arq or not arq.filename:
            return {"status": "erro", "erro": "Nenhum arquivo enviado."}, 400
        conteudo = arq.read(LIMITE_ANALISE + 1)
        if len(conteudo) > LIMITE_ANALISE:
            return {"status": "erro", "erro": f"Arquivo acima de {LIMITE_ANALISE // (1024 * 1024)} MB."}, 400
        nome = Path(arq.filename).name[:200]
        try:
            mapa = json.loads(request.form.get("mapa") or "null")
        except ValueError:
            mapa = None
        try:
            lt = analise_leitores.ler(nome, conteudo, mapa if isinstance(mapa, dict) else None)
            if lt.tipo == "PRECISA_MAPEAR":
                salvo = analise.mapa_salvo(g.con, lt.previa.get("assinatura", ""))
                if salvo:
                    try:
                        lt = analise_leitores.ler(nome, conteudo, salvo)
                        lt.avisos.append("Mapeamento de colunas lembrado de uma importação anterior.")
                    except analise_leitores.ErroAnalise:
                        pass
            if lt.tipo == "PRECISA_MAPEAR":
                return {"status": "mapear", "previa": lt.previa}
            apelido = request.form.get("conta", "").strip()
            if analise.precisa_conta(lt) and not apelido:
                return {"status": "conta", "contas": [b["apelido"] for b in analise.contas_bancarias(g.con, [empresa])],
                        "tipo_rotulo": analise_leitores.TIPOS[lt.tipo], "transacoes": len(lt.extrato)}
            g.con.execute("BEGIN IMMEDIATE")
            try:
                r = analise.importar(g.con, empresa, nome, conteudo, lt, g.usuario["nome"], agora(), apelido)
                if isinstance(mapa, dict) and mapa.get("assinatura"):
                    analise.salvar_mapa(g.con, str(mapa["assinatura"])[:2000],
                                        {k: mapa[k] for k in ("tipo", "cabecalho_linha", "colunas") if k in mapa},
                                        g.usuario["nome"], agora())
                g.con.execute("COMMIT")
            except Exception:
                g.con.execute("ROLLBACK")
                raise
        except analise_leitores.ErroAnalise as exc:
            return {"status": "erro", "erro": str(exc)}, 400
        registrar(auth.ANALISE, detalhe=f"Importou {nome} ({r['tipo_rotulo']}) em {carteira.formata_documento(empresa)}: "
                                        f"{r['novos']} novo(s), {r['atualizados']} atualizado(s), {r['mantidos']} mantido(s)")
        return {"status": "ok", **r}

    @app.get("/analise/dados")
    def analise_dados():
        return analise.dados(g.con, filtros_analise())

    @app.get("/analise/movimentos")
    def analise_movimentos():
        tipo = "extrato" if request.args.get("tipo") == "extrato" else "lancamentos"
        try:
            pagina = int(request.args.get("pagina", "1"))
        except ValueError:
            pagina = 1
        return analise.movimentos(g.con, filtros_analise(), tipo, pagina, busca=request.args.get("busca", "").strip()[:80])

    @app.get("/analise/contas")
    def analise_contas():
        empresa = request.args.get("empresa", "")
        return {"contas": analise.contas_para_filtro(g.con, empresa)}

    @app.post("/analise/natureza")
    def analise_natureza():
        empresa = request.form.get("empresa", "")
        try:
            codigo = int(request.form.get("codigo", ""))
            g.con.execute("BEGIN IMMEDIATE")
            try:
                analise.corrigir_natureza(g.con, empresa, codigo, request.form.get("natureza", ""), g.usuario["nome"],
                                          agora())
                g.con.execute("COMMIT")
            except Exception:
                g.con.execute("ROLLBACK")
                raise
        except (ValueError, analise_leitores.ErroAnalise) as exc:
            return {"status": "erro", "erro": str(exc) if isinstance(exc, analise_leitores.ErroAnalise)
                    else "Conta inválida."}, 400
        nat = request.form.get("natureza", "")
        registrar(auth.ANALISE, detalhe=f"Natureza da conta {codigo} de {carteira.formata_documento(empresa)}: "
                                        + (analise.NATUREZAS[nat] if nat else "volta à automática"))
        return {"status": "ok"}

    @app.post("/analise/banco")
    def analise_banco():
        try:
            banco_id = int(request.form.get("banco", ""))
            cod = request.form.get("conta_contabil", "").strip()
            codigo = int(cod) if cod else None
            b = analise.ligar_conta_contabil(g.con, banco_id, codigo)
        except ValueError as exc:
            msg = str(exc) if isinstance(exc, analise_leitores.ErroAnalise) else "Informe o código reduzido da conta."
            flash(msg, "erro")
            return redirect(url_for("analise_tela") + "#bancos")
        registrar(auth.ANALISE, detalhe=f"Conta bancária '{b['apelido']}' ligada à conta contábil {codigo or '(nenhuma)'}")
        flash(f"Conta bancária '{b['apelido']}' " + (f"ligada à conta contábil {codigo}." if codigo
                                                     else "sem conta contábil ligada."), "sucesso")
        return redirect(url_for("analise_tela") + "#bancos")

    @app.post("/analise/importacao/<int:iid>/desfazer")
    def analise_desfazer(iid: int):
        g.con.execute("BEGIN IMMEDIATE")
        try:
            n = analise.desfazer(g.con, iid, g.usuario["nome"], request.form.get("motivo", ""), agora())
            g.con.execute("COMMIT")
        except analise_leitores.ErroAnalise as exc:
            g.con.execute("ROLLBACK")
            flash(str(exc), "erro")
            return redirect(url_for("analise_tela") + "#importacoes")
        except Exception:
            g.con.execute("ROLLBACK")
            raise
        registrar(auth.ANALISE, detalhe=f"Desfez a importação nº {iid}: {n['removidos']} removido(s), "
                                        f"{n['restaurados']} saldo(s) restaurado(s), {n['mantidos']} mantido(s) por "
                                        "outra importação")
        extra = (f" {n['restaurados']} saldo(s) voltaram ao valor anterior." if n["restaurados"] else "") +             (f" {n['mantidos']} registro(s) ficaram porque outra importação ativa também os trouxe." if n["mantidos"]
             else "")
        flash(f"Importação nº {iid} desfeita: {n['removidos']} registro(s) removido(s).{extra}", "sucesso")
        return redirect(url_for("analise_tela") + "#importacoes")

    @app.get("/agenda")
    def agenda_tela():
        registrar_aba("Agenda de vencimentos")
        deps_ok, dep, todas, quem, periodo = _filtros_agenda()
        hoje = agora().date()
        lista = agenda.itens(g.con, dep, hoje, int(periodo), None if quem == "todas" else g.usuario["id"])
        for x in lista:
            x["pode"] = bool(x["etapa_id"]) and x["status"] in etapas.ABERTAS_TAREFA and (
                eh_admin() or x["responsavel_id"] == g.usuario["id"])
        return render_template("agenda.html", grupos=agenda.agrupar(lista, hoje), resumo=agenda.resumo(lista, hoje),
                               dep=dep, deps_ok=deps_ok, todas=todas, quem=quem, periodo=periodo,
                               periodos=agenda.PERIODOS, comp_br=tarefas.comp_br,
                               deps={d["codigo"]: d for d in gestao.departamentos(g.con)},
                               algum_marcavel=any(x["pode"] for x in lista))

    @app.post("/agenda/concluir")
    def agenda_concluir():
        _deps_ok, dep, _todas, quem, periodo = _filtros_agenda()
        ids = [i for i in request.form.getlist("etapas", type=int) if i]
        voltar = url_for("agenda_tela", setor=dep, quem=quem, periodo=periodo)
        if not ids:
            flash("Marque as etapas que quer concluir.", "aviso")
            return redirect(voltar)
        hoje, feitas, puladas, nomes = agora().date(), 0, 0, {}
        g.con.execute("BEGIN IMMEDIATE")
        try:
            for eid in ids:
                e = g.con.execute("SELECT tarefa_id, nome FROM tarefa_etapas WHERE id = ? AND situacao = 'PENDENTE'",
                                  (eid,)).fetchone()
                t = tarefas.tarefa(g.con, e["tarefa_id"], hoje) if e else None
                if t is None or t["departamento"] != dep or not pode_ver_tarefa(t, editar=True) or not etapas.pode_mexer(t, g.usuario):
                    puladas += 1
                    continue
                try:
                    etapas.executar(g.con, t, eid, "CONCLUIR", g.usuario, "concluída pela agenda (em lote)", agora())
                except etapas.ErroEtapa:
                    puladas += 1
                    continue
                feitas += 1
                nomes[e["nome"]] = nomes.get(e["nome"], 0) + 1
            g.con.execute("COMMIT")
        except Exception:
            g.con.execute("ROLLBACK")
            raise
        if feitas:
            registrar(auth.TAREFA, detalhe=f"Concluiu {feitas} etapa(s) pela agenda ({dep}): "
                                           + ", ".join(f"{n} ×{q}" for n, q in sorted(nomes.items())))
        flash(f"{feitas} etapa(s) concluída(s)." + (f" {puladas} não puderam ser concluídas (já concluídas ou de "
                                                    "outro responsável)." if puladas else ""),
              "sucesso" if feitas else "aviso")
        return redirect(voltar)

    # ------------------------------------------------------------------ comprovantes (30/11/2026)
    @app.post("/tarefas/<int:tid>/comprovantes")
    def comprovante_enviar(tid: int):
        t = tarefas.tarefa(g.con, tid, agora().date())
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t, editar=True) or not etapas.pode_mexer(t, g.usuario):
            negar(f"comprovante da tarefa {tid}")
        eid = request.form.get("etapa_id", type=int)
        e = None
        if eid:
            e = g.con.execute("SELECT * FROM tarefa_etapas WHERE id = ? AND tarefa_id = ?", (eid, tid)).fetchone()
            if e is None:
                abort(404)
        arqs = [(f.filename or "", f.read()) for f in request.files.getlist("arquivos") if f.filename]
        try:
            n = comprovantes.enviar(g.con, pasta_comprovantes, tid, eid, arqs, g.nome, agora())
        except comprovantes.ErroComprovante as exc:
            flash(str(exc), "erro")
        else:
            onde = f"etapa {e['nome']}" if e else "tarefa"
            if n:
                g.con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES "
                              "(?, ?, ?, 'COMPROVANTE', ?)", (tid, db.agora_txt(agora()), g.nome,
                                                             f"{n} arquivo(s) na {onde}"))
                registrar(auth.TAREFA, detalhe=f"Anexou {n} comprovante(s) na {onde} – {t['obrigacao']} – "
                                               f"{t['apelido'] or t['empresa_nome']} ({tarefas.comp_br(t['competencia'])})")
            flash(f"{n} comprovante(s) anexado(s). Ficam guardados por 1 mês." if n
                  else "Esse arquivo já estava anexado.", "sucesso" if n else "aviso")
        return redirect(url_for("tarefa_ver", tid=tid, de=de_seguro(request.form.get("de")))
                        + (f"#etapa-{eid}" if eid else "#comprovantes"))

    @app.get("/comprovantes/<int:cid>")
    def comprovante_baixar(cid: int):
        c = comprovantes.um(g.con, cid)
        t = tarefas.tarefa(g.con, c["tarefa_id"], agora().date()) if c else None
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t):
            negar(f"comprovante {cid}")
        arq = comprovantes.caminho(pasta_comprovantes, c)
        if arq is None:
            abort(404)
        inline = arq.suffix in (".pdf", ".png", ".jpg", ".jpeg") and request.args.get("baixar") != "1"
        return send_file(arq, as_attachment=not inline, download_name=c["nome"])

    @app.post("/comprovantes/<int:cid>/remover")
    def comprovante_remover(cid: int):
        c = comprovantes.um(g.con, cid)
        t = tarefas.tarefa(g.con, c["tarefa_id"], agora().date()) if c else None
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t, editar=True) or not etapas.pode_mexer(t, g.usuario):
            negar(f"comprovante {cid}")
        try:
            comprovantes.remover(g.con, pasta_comprovantes, cid, g.nome, agora())
        except comprovantes.ErroComprovante as exc:
            flash(str(exc), "erro")
        else:
            g.con.execute("INSERT INTO tarefa_eventos (tarefa_id, data_hora, usuario, acao, detalhe) VALUES "
                          "(?, ?, ?, 'COMPROVANTE_REMOVIDO', ?)", (t["id"], db.agora_txt(agora()), g.nome, c["nome"]))
            registrar(auth.TAREFA, detalhe=f"Removeu o comprovante {c['nome']} – {t['obrigacao']} – "
                                           f"{t['apelido'] or t['empresa_nome']}")
            flash("Comprovante removido.", "sucesso")
        return redirect(url_for("tarefa_ver", tid=t["id"], de=de_seguro(request.form.get("de")))
                        + (f"#etapa-{c['etapa_id']}" if c["etapa_id"] else "#comprovantes"))

    @app.post("/tarefas/<int:tid>/etapa")
    def tarefa_etapa(tid: int):
        hoje = agora().date()
        t = tarefas.tarefa(g.con, tid, hoje)
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t, editar=True):
            negar(f"tarefa {tid}")
        acao = request.form.get("acao", "")
        try:
            g.con.execute("BEGIN IMMEDIATE")
            try:
                msg = etapas.executar(g.con, t, request.form.get("etapa_id", type=int) or 0, acao, g.usuario,
                                      request.form.get("obs", ""), agora())
                g.con.execute("COMMIT")
            except Exception:
                g.con.execute("ROLLBACK")
                raise
        except etapas.ErroEtapa as exc:
            flash(str(exc), "erro")
        else:
            e = g.con.execute("SELECT ordem, nome FROM tarefa_etapas WHERE id = ?",
                              (request.form.get("etapa_id", type=int),)).fetchone()
            verbo = {"CONCLUIR": "Concluiu a etapa", "NAO_APLICA": "Marcou como não se aplica",
                     "DESFAZER": "Voltou para pendente"}.get(acao, acao)
            registrar(auth.TAREFA, detalhe=f"{verbo} {e['ordem']}. {e['nome']} – {t['obrigacao']} – "
                                           f"{t['apelido'] or t['empresa_nome']} ({tarefas.comp_br(t['competencia'])})")
            flash(msg, "sucesso")
        return redirect(url_for("tarefa_ver", tid=tid, de=de_seguro(request.form.get("de"))) + "#etapas")

    # ---------------------------------------------------------------- controle por banco (03/12/2026)
    def pode_bancos(cnpj: str) -> bool:
        """Cadastra/encerra contas bancárias: Admin, coordenador do Contábil ou o responsável da carteira do Contábil."""
        if pode_coordenar("CONTABIL"):
            return True
        return g.usuario["departamento"] == "CONTABIL" and g.con.execute(
            "SELECT 1 FROM carteira k JOIN empresas e ON e.cnpj = k.empresa WHERE k.empresa = ? AND k.departamento = "
            "'CONTABIL' AND k.usuario_id = ? AND e.ativa = 1", (cnpj, g.usuario["id"])).fetchone() is not None

    def _volta_bancos(cnpj: str, ancora: str = "#bancos"):
        tid = request.form.get("tarefa", type=int)
        if tid:
            t = tarefas.tarefa(g.con, tid, agora().date())
            if t is not None and t["empresa"] == cnpj and pode_ver_tarefa(t):
                return redirect(url_for("tarefa_ver", tid=tid, de=de_seguro(request.form.get("de")))
                                + (f"#etapa-{request.form.get('etapa_id', type=int)}" if request.form.get("etapa_id")
                                   else "#etapas"))
        return redirect(url_for("empresa_ficha", cnpj=cnpj) + ancora)

    @app.post("/tarefas/<int:tid>/bancos")
    def tarefa_banco(tid: int):
        t = tarefas.tarefa(g.con, tid, agora().date())
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t, editar=True):
            negar(f"tarefa {tid}")
        acao = request.form.get("acao", "")
        try:
            msg = _transacao(lambda: bancos_extrato.marcar(
                g.con, t, request.form.get("etapa_id", type=int) or 0, request.form.get("banco_id", type=int) or 0,
                acao, g.usuario, request.form.get("obs", ""), agora()))
        except bancos_extrato.ErroBanco as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.TAREFA, detalhe=f"Extrato por banco – {t['apelido'] or t['empresa_nome']} "
                                           f"({tarefas.comp_br(t['competencia'])}): {msg}")
            flash(msg, "sucesso")
        return redirect(url_for("tarefa_ver", tid=tid, de=de_seguro(request.form.get("de")))
                        + f"#etapa-{request.form.get('etapa_id', type=int) or ''}")

    @app.post("/empresas/<cnpj>/bancos")
    def empresa_banco_salvar(cnpj: str):
        e = carteira.empresa(g.con, cnpj)
        if e is None:
            abort(404)
        if not e["ativa"] or not pode_bancos(cnpj):
            negar(f"contas bancárias da empresa {cnpj}", "Só o responsável pela empresa no Contábil, o coordenador "
                                                         "do Contábil ou o Admin cadastram contas bancárias.")
        codigos = request.form.getlist("sugestao")
        try:
            if codigos:      # incluir sugestões do plano de contas (uma ou várias)
                sug = {s["codigo"]: s for s in bancos_extrato.sugestoes(g.con, cnpj)}
                escolhidas = [sug[c] for c in codigos if c in sug]
                if not escolhidas:
                    raise bancos_extrato.ErroBanco("Nenhuma sugestão válida selecionada.")
                feitos = _transacao(lambda: [bancos_extrato.salvar(
                    g.con, cnpj, {"nome": s["descricao"], "conta_contabil": s["codigo"]}, g.usuario["nome"],
                    agora=agora())["nome"] for s in escolhidas])
                texto = "Contas incluídas pelo plano de contas: " + ", ".join(feitos)
            else:
                bid = request.form.get("banco_id", type=int)
                campos = {k: request.form.get(k, "") for k in ("nome", "banco", "agencia_conta", "conta_contabil")}
                b = _transacao(lambda: bancos_extrato.salvar(g.con, cnpj, campos, g.usuario["nome"], bid, agora()))
                texto = f"Conta bancária {'alterada' if bid else 'incluída'}: {b['nome']}"
        except bancos_extrato.ErroBanco as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.EMPRESA, detalhe=f"{texto} – {e['apelido'] or e['nome']}")
            flash(texto + ".", "sucesso")
        return _volta_bancos(cnpj)

    @app.post("/empresas/<cnpj>/bancos/<int:bid>/situacao")
    def empresa_banco_situacao(cnpj: str, bid: int):
        e = carteira.empresa(g.con, cnpj)
        if e is None:
            abort(404)
        if not e["ativa"] or not pode_bancos(cnpj):
            negar(f"contas bancárias da empresa {cnpj}")
        acao = request.form.get("acao", "")
        try:
            b = _transacao(lambda: bancos_extrato.mudar_situacao(g.con, cnpj, bid, acao, g.usuario["nome"],
                                                                 request.form.get("motivo", ""), agora()))
        except bancos_extrato.ErroBanco as exc:
            flash(str(exc), "erro")
        else:
            verbo = "encerrada" if acao == "ENCERRAR" else "reativada"
            registrar(auth.EMPRESA, detalhe=f"Conta bancária {verbo}: {b['nome']} – {e['apelido'] or e['nome']}")
            flash(f"Conta {b['nome']} {verbo}." + (" Sai das próximas conferências de extrato." if acao == "ENCERRAR"
                                                    else ""), "sucesso")
        return _volta_bancos(cnpj)

    # ---------------------------------------------------------------- pendência "Aguardando Fiscal" (03/12/2026)
    def _transacao(funcao):
        g.con.execute("BEGIN IMMEDIATE")
        try:
            r = funcao()
            g.con.execute("COMMIT")
            return r
        except Exception:
            g.con.execute("ROLLBACK")
            raise

    def _descr_pend(p) -> str:
        return (f"{p['empresa_rotulo']} – etapa {p['etapa_nome']} ({tarefas.comp_br(p['competencia'])})")

    @app.post("/tarefas/<int:tid>/aguardar-fiscal")
    def tarefa_aguardar_fiscal(tid: int):
        t = tarefas.tarefa(g.con, tid, agora().date())
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t, editar=True):
            negar(f"tarefa {tid}")
        try:
            p = _transacao(lambda: pendencias_fiscal.abrir(g.con, t, request.form.get("etapa_id", type=int) or 0,
                                                            request.form.get("descricao", ""), g.usuario, agora()))
        except pendencias_fiscal.ErroPendencia as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.TAREFA, detalhe=f"Aguardando Fiscal: {_descr_pend(p)} – para {p['com_quem']}: "
                                           f"{p['descricao']}")
            flash(f"Etapa sinalizada como aguardando o Fiscal. Avisado: {p['com_quem']}.", "sucesso")
        return redirect(url_for("tarefa_ver", tid=tid, de=de_seguro(request.form.get("de"))) + "#etapas")

    def _volta_pendencia(p):
        volta = request.form.get("volta", "")
        if volta == "tarefa" and p is not None:
            t = tarefas.tarefa(g.con, p["tarefa_id"], agora().date())
            if t is not None and pode_ver_tarefa(t):
                return redirect(url_for("tarefa_ver", tid=t["id"]) + "#etapas")
        tid_f = request.form.get("tarefa_fiscal", type=int)
        if volta == "fiscal" and tid_f:
            t = tarefas.tarefa(g.con, tid_f, agora().date())
            if t is not None and pode_ver_tarefa(t):
                return redirect(url_for("tarefa_ver", tid=tid_f) + "#pendencias-contabil")
        if volta == "empresa" and p is not None:
            return redirect(url_for("empresa_ficha", cnpj=p["empresa"]) + "#pendencias-fiscal")
        return redirect(url_for("pendencias_fiscal_tela", situacao=("ENCERRADAS" if p and p["situacao"] != "ABERTA"
                                                                     else request.form.get("situacao") or None))
                        + (f"#pend-{p['id']}" if p else ""))

    def _pendencia_post(pid: int, funcao, verbo: str):
        p = pendencias_fiscal.obter(g.con, pid)
        if p is None:
            abort(404)
        if not pendencias_fiscal.pode_ver(p, g.usuario):
            negar(f"pendência do Fiscal {pid}")
        try:
            p = _transacao(funcao)
        except pendencias_fiscal.ErroPendencia as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.TAREFA, detalhe=f"{verbo} a pendência do Fiscal: {_descr_pend(p)}"
                                           + (f" – {p['resposta']}" if p["resposta"] else ""))
            flash({"LIBERADA": "Pendência liberada: o Contábil foi avisado e a etapa destravou.",
                   "RECUSADA": "Pendência recusada: o Contábil foi avisado.",
                   "CANCELADA": "Pendência cancelada: a etapa destravou."}[p["situacao"]], "sucesso")
        return _volta_pendencia(p)

    @app.post("/pendencias-fiscal/<int:pid>/responder")
    def pendencia_responder(pid: int):
        acao = request.form.get("acao", "")
        return _pendencia_post(pid, lambda: pendencias_fiscal.responder(g.con, pid, acao, request.form.get("texto", ""),
                                                                        g.usuario, agora()),
                               "Liberou" if acao == "LIBERAR" else "Recusou")

    @app.post("/pendencias-fiscal/<int:pid>/cancelar")
    def pendencia_cancelar(pid: int):
        return _pendencia_post(pid, lambda: pendencias_fiscal.cancelar(g.con, pid, request.form.get("texto", ""),
                                                                       g.usuario, agora()), "Cancelou")

    @app.get("/pendencias-fiscal")
    def pendencias_fiscal_tela():
        if not (pode_departamento("FISCAL") or pode_departamento("CONTABIL")):
            negar("pendências Contábil × Fiscal")
        registrar_aba("Pendências Contábil × Fiscal")
        situacao = request.args.get("situacao", "ABERTAS")
        situacao = situacao if situacao in ("ABERTAS", "ENCERRADAS", "TODAS") else "ABERTAS"
        comp = request.args.get("competencia", "")
        comp = comp if re.fullmatch(r"\d{4}-\d{2}", comp) else ""
        busca = request.args.get("busca", "")[:80]
        lista = pendencias_fiscal.listar(g.con, g.usuario, situacao, comp, busca=busca)
        comps = [r["competencia"] for r in g.con.execute(
            "SELECT DISTINCT competencia FROM pendencias_fiscal ORDER BY competencia DESC")]
        return render_template("pendencias_fiscal.html", lista=lista, situacao=situacao, comp=comp, comps=comps,
                               busca=busca, comp_br=tarefas.comp_br, cont=pendencias_fiscal.contagem_abertas(g.con, g.usuario),
                               pode_cancelar_p=lambda p: pendencias_fiscal.pode_cancelar(p, g.usuario),
                               pode_responder_p=lambda p: pendencias_fiscal.pode_responder(p, g.usuario),
                               pend_eventos=lambda pid: pendencias_fiscal.eventos(g.con, pid),
                               acoes_ev=pendencias_fiscal.ACOES_EV)

    # ---------------------------------------------------------------- alerta de retificação do Fiscal (04/12/2026)
    @app.post("/tarefas/<int:tid>/retificacao")
    def tarefa_retificacao(tid: int):
        t = tarefas.tarefa(g.con, tid, agora().date())
        if t is None:
            abort(404)
        if not pode_ver_tarefa(t):
            negar(f"tarefa {tid}")
        etapa_id = request.form.get("etapa_id", type=int) or 0
        campos = {k: request.form.get(k, "") for k in ("tributo", "competencia", "descricao", "valor_anterior",
                                                        "valor_novo")}
        try:
            r = _transacao(lambda: retificacoes.sinalizar(g.con, t, etapa_id, campos, g.usuario, agora()))
        except retificacoes.ErroRetificacao as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.TAREFA, detalhe=f"Sinalizou retificação de {r['tributo_rotulo']} {r['comp_br']} – "
                                           f"{r['empresa_rotulo']}: {r['descricao']}")
            flash(f"Retificação de {r['tributo_rotulo']} ({r['comp_br']}) sinalizada: o Contábil foi avisado.",
                  "sucesso")
        return redirect(url_for("tarefa_ver", tid=tid, de=de_seguro(request.form.get("de"))) + f"#etapa-{etapa_id}")

    def _retificacao_post(rid: int, funcao, verbo: str):
        r = retificacoes.obter(g.con, rid)
        if r is None:
            abort(404)
        if not retificacoes.pode_ver(r, g.usuario):
            negar(f"retificação {rid}")
        try:
            r = _transacao(funcao)
        except retificacoes.ErroRetificacao as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.TAREFA, detalhe=f"{verbo} a retificação de {r['tributo_rotulo']} {r['comp_br']} – "
                                           f"{r['empresa_rotulo']}")
            flash(f"Retificação de {r['tributo_rotulo']} ({r['comp_br']}): "
                  + ("ciência registrada." if verbo == "Deu ciência" else "cancelada."), "sucesso")
        return redirect((de_seguro(request.form.get("volta")) or url_for("empresa_ficha", cnpj=r["empresa"]))
                        + "#retificacoes")

    @app.post("/retificacoes/<int:rid>/ciencia")
    def retificacao_ciencia(rid: int):
        return _retificacao_post(rid, lambda: retificacoes.dar_ciencia(g.con, rid, request.form.get("texto", ""),
                                                                       g.usuario, agora()), "Deu ciência")

    @app.post("/retificacoes/<int:rid>/cancelar")
    def retificacao_cancelar(rid: int):
        return _retificacao_post(rid, lambda: retificacoes.cancelar(g.con, rid, request.form.get("texto", ""),
                                                                    g.usuario, agora()), "Cancelou")

    @app.post("/tarefas/gerar")
    def tarefas_gerar():
        try:
            r = tarefas.gerar(g.con, request.form.get("competencia", ""), g.nome, agora())
        except tarefas.ErroTarefa as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.TAREFA, detalhe=f"Gerou {r['criadas']} tarefa(s) da competência "
                                           f"{tarefas.comp_br(r['competencia'])} (manual)")
            flash(f"Competência {tarefas.comp_br(r['competencia'])}: {r['criadas']} tarefa(s) criada(s)"
                  + (f", {r['sem_responsavel']} sem responsável na carteira" if r["sem_responsavel"] else "")
                  + ". As que já existiam não foram duplicadas.", "sucesso")
        return redirect(url_for("configuracoes"))

    @app.post("/tarefas/inicio")
    def tarefas_inicio():
        comp = request.form.get("competencia", "")
        try:
            comp = tarefas.validar_competencia(comp) if comp else ""
        except tarefas.ErroTarefa as exc:
            flash(str(exc), "erro")
            return redirect(url_for("configuracoes"))
        db.gravar_parametro(g.con, "tarefas_inicio", comp)
        registrar(auth.TAREFA, detalhe=f"Definiu o início das tarefas na competência {tarefas.comp_br(comp) or '(automático)'}")
        flash(f"As tarefas passam a ser geradas a partir da competência {tarefas.comp_br(comp)}." if comp
              else "Início das tarefas: automático (mês anterior ao atual).", "sucesso")
        return redirect(url_for("configuracoes"))

    @app.post("/feriados")
    def feriado_salvar():
        try:
            data = dt.date.fromisoformat(request.form.get("data", "")).isoformat()
            desc = " ".join(request.form.get("descricao", "").split())[:80]
            uf = (request.form.get("uf") or "").strip().upper()
            mun = " ".join((request.form.get("municipio") or "").split()).upper()[:60]
            if not desc or (uf and uf not in perfil_fiscal.UFS) or (mun and not uf):
                raise ValueError
        except ValueError:
            flash("Informe a data e a descrição do feriado (município só com a UF).", "erro")
        else:
            g.con.execute("INSERT INTO feriados (data, descricao, uf, municipio) VALUES (?, ?, ?, ?) "
                          "ON CONFLICT(data, uf, municipio) DO UPDATE SET descricao = excluded.descricao",
                          (data, desc, uf, mun))
            onde = f"{mun}/{uf}" if mun else (uf or "nacional")
            registrar(auth.TAREFA, detalhe=f"Cadastrou o feriado {data} ({desc}, {onde})")
            flash("Feriado salvo. Vale para os prazos das tarefas geradas a partir de agora.", "sucesso")
        return redirect(url_for("configuracoes") + "#feriados")

    @app.post("/feriados/<int:fid>/excluir")
    def feriado_excluir(fid: int):
        f = g.con.execute("SELECT * FROM feriados WHERE id = ?", (fid,)).fetchone()
        if f is not None:
            g.con.execute("DELETE FROM feriados WHERE id = ?", (fid,))
            registrar(auth.TAREFA, detalhe=f"Excluiu o feriado {f['data']} ({f['descricao']})")
        return redirect(url_for("configuracoes") + "#feriados")

    # ------------------------------------------------------------------ gerenciar senhas e usuários (Admin)
    @app.get("/senhas")
    def senhas():
        registrar_aba("Gerenciar Senhas")
        momento = agora()
        if gestao.expurgar_excluidos(g.con, momento):
            registrar(auth.USUARIO, detalhe="Exclusão permanente de usuário(s) após 20 dias (login liberado)")
        editar = request.args.get("editar", type=int)
        confirmar = g.con.execute("SELECT * FROM usuarios WHERE id = ? AND ativo = 1 AND id <> ?",
                                  (request.args.get("confirmar", type=int), g.usuario["id"])).fetchone()
        excluir = g.con.execute("SELECT * FROM usuarios WHERE id = ? AND excluido_em IS NULL AND id <> ?",
                                (request.args.get("excluir", type=int), g.usuario["id"])).fetchone()
        return render_template("senhas.html", **dados_senhas(), editar=editar, form=session.pop("form_gestao", None),
                               temporaria=None, confirmar=confirmar, excluir=excluir,
                               vinc_excluir=gestao.vinculos(g.con, excluir["id"]) if excluir else None,
                               vinc_editar=gestao.vinculos(g.con, editar) if editar else None)

    def dados_senhas() -> dict:
        momento = agora()
        excluidos = [dict(u, restaurar_ate=gestao.restaurar_ate(u)) for u in gestao.usuarios(g.con, excluidos=True)]
        for u in excluidos:
            u["pode_restaurar"] = u["restaurar_ate"] is not None and momento <= u["restaurar_ate"]
        return {"usuarios": gestao.usuarios(g.con), "deps": gestao.departamentos(g.con), "excluidos": excluidos,
                "fotos_opcoes": fotos.FOTOS}

    @app.post("/senhas/<int:uid>/excluir")
    def usuario_excluir(uid: int):
        alvo = g.con.execute("SELECT * FROM usuarios WHERE id = ? AND excluido_em IS NULL", (uid,)).fetchone()
        if alvo is None:
            abort(404)
        if (request.form.get("confirmacao") or "").strip().lower() != alvo["login"]:
            flash("Para excluir, digite exatamente o login do usuário na confirmação.", "erro")
            return redirect(url_for("senhas", excluir=uid))
        try:
            resumo = gestao.excluir_usuario(g.con, uid, g.usuario, agora())
        except gestao.ErroGestao as exc:
            flash(str(exc), "erro")
            return redirect(url_for("senhas"))
        app.extensions["presenca"].sair_de_tudo(uid, agora())
        registrar(auth.USUARIO, detalhe=f"Excluiu o usuário {alvo['login']} ({alvo['nome']}); ficaram sem "
                                        f"responsável: {gestao.descrever_vinculos(resumo)}. Restaurável por "
                                        f"{gestao.DIAS_RESTAURAR} dias")
        flash(f"{alvo['nome']} foi excluído(a). Ficaram sem responsável: {gestao.descrever_vinculos(resumo)}. "
              f"Pode ser restaurado(a) por {gestao.DIAS_RESTAURAR} dias.", "sucesso")
        return redirect(url_for("senhas"))

    @app.post("/senhas/<int:uid>/restaurar")
    def usuario_restaurar(uid: int):
        try:
            u = gestao.restaurar_usuario(g.con, uid, agora())
        except gestao.ErroGestao as exc:
            flash(str(exc), "erro")
            return redirect(url_for("senhas"))
        registrar(auth.USUARIO, detalhe=f"Restaurou o usuário {u['login']} ({u['nome']})")
        flash(f"{u['nome']} foi restaurado(a) e já pode entrar com a mesma senha. As empresas e tarefas não voltam "
              "sozinhas: atribua de novo em Empresas e Carteira.", "sucesso")
        return redirect(url_for("senhas"))

    @app.post("/senhas/usuario")
    def usuario_salvar():
        uid = request.form.get("id", type=int)
        campos = {k: request.form.get(k, "") for k in ("login", "nome", "perfil", "departamento")}
        try:
            if uid is None:
                novo, temporaria = gestao.criar_usuario(g.con, campos["login"], campos["nome"], campos["perfil"],
                                                        campos["departamento"], agora=agora(), cofre=cofre_senhas)
            else:
                ativo = request.form.get("ativo") == "1"
                atual = g.con.execute("SELECT * FROM usuarios WHERE id = ? AND excluido_em IS NULL", (uid,)).fetchone()
                desativando = atual is not None and atual["ativo"] and not ativo
                if desativando:
                    gestao.checar_saida(g.con, atual, g.usuario["id"], "desativar")
                g.con.execute("BEGIN IMMEDIATE")
                try:
                    antes = gestao.alterar_usuario(g.con, uid, campos["nome"], campos["perfil"],
                                                   campos["departamento"], ativo)
                    liberados = gestao.liberar_vinculos(g.con, uid, g.usuario["nome"], agora()) if desativando else None
                    g.con.execute("COMMIT")
                except Exception:
                    g.con.execute("ROLLBACK")
                    raise
                if desativando:
                    app.extensions["presenca"].sair_de_tudo(uid, agora())
        except gestao.ErroGestao as exc:
            flash(str(exc), "erro")
            session["form_gestao"] = campos
            return redirect(url_for("senhas", **({"editar": uid} if uid else {})))
        coordena = int(request.form.get("coordenador") == "1" and campos["perfil"] == auth.COLABORADOR)
        g.con.execute("UPDATE usuarios SET coordenador = ? WHERE id = ?", (coordena, uid if uid is not None else novo))
        if uid is None:
            u = g.con.execute("SELECT * FROM usuarios WHERE id = ?", (novo,)).fetchone()
            registrar(auth.USUARIO, detalhe=f"Criou o usuário {u['login']} ({u['perfil']}, "
                                            f"{u['departamento'] or 'todos'}{', coordenador' if coordena else ''})")
            return render_template("senhas.html", **dados_senhas(),
                                   editar=None, form=None, temporaria={"usuario": u, "senha": temporaria})
        situacao = "ativo" if request.form.get("ativo") == "1" else "desativado"
        registrar(auth.USUARIO, detalhe=f"Alterou o usuário {antes['login']}: {campos['perfil']}, "
                                        f"{campos['departamento'] or 'todos'}{', coordenador' if coordena else ''}, "
                                        f"{situacao}")
        if liberados is not None:
            registrar(auth.USUARIO, detalhe=f"Ao desativar {antes['login']}, ficaram sem responsável: "
                                            f"{gestao.descrever_vinculos(liberados)}")
            flash(f"Usuário desativado. Ficaram sem responsável: {gestao.descrever_vinculos(liberados)}.", "sucesso")
        else:
            flash("Usuário atualizado. Se o acesso mudou, a sessão dele foi encerrada.", "sucesso")
        return redirect(url_for("senhas"))

    @app.post("/senhas/<int:uid>/redefinir")
    def senha_redefinir(uid: int):
        u = g.con.execute("SELECT * FROM usuarios WHERE id = ? AND ativo = 1", (uid,)).fetchone()
        if u is None:
            abort(404)
        if u["id"] == g.usuario["id"]:
            flash("Para a sua própria senha use \"Minha senha\" (pede a senha atual).", "aviso")
            return redirect(url_for("senhas"))
        temporaria = gestao.redefinir_senha(g.con, uid, cofre_senhas)
        registrar(auth.SENHA_REDEFINIDA, detalhe=f"senha temporária gerada para {u['login']} pelo Admin")
        return render_template("senhas.html", **dados_senhas(),
                               editar=None, form=None, temporaria={"usuario": u, "senha": temporaria})

    @app.post("/senhas/<int:uid>/visualizar")
    def senha_visualizar(uid: int):
        """Mostra a senha atual (decisão do usuário em 23/11/2026). Só nesta resposta; cada consulta vai para o log."""
        u = g.con.execute("SELECT * FROM usuarios WHERE id = ?", (uid,)).fetchone()
        if u is None:
            abort(404)
        senha = cofre_senhas.decifrar(u["senha_cifrada"])
        registrar(auth.SENHA_VISUALIZADA, detalhe=f"consultou a senha de {u['login']}"
                                                  + ("" if senha else " (indisponível)"))
        if request.headers.get("X-Requested-With") == "fetch":  # botão de olho (menu.js): mostra sem recarregar
            resp = app.json.response({"senha": senha, "disponivel": senha is not None})
            resp.headers["Cache-Control"] = "no-store"
            return resp
        return render_template("senhas.html", **dados_senhas(),
                               editar=None, form=None, temporaria=None, visivel={"id": u["id"], "senha": senha})

    @app.post("/presenca")
    def presenca_sinal():
        """Sinal de vida da aba (static/menu.js). Responde quem está online; não renova a sessão nem vai para o log."""
        momento, uid = agora(), g.usuario["id"]
        aba = (request.form.get("aba") or "").strip()[:40]
        if not aba:
            abort(400, "Aba não informada.")
        try:
            marca = float(request.form.get("marca") or 0)
        except ValueError:
            marca = 0.0
        if request.form.get("saindo"):
            pres.saiu(uid, aba, marca, momento)
            pres.gravar(g.con, uid, momento, forcar=True)
            return Response(status=204)
        pres.sinal(uid, aba, marca, momento)
        pres.gravar(g.con, uid, momento)
        on = pres.online(momento) | {uid}
        # colaborador recebe só o próprio status (a lista de quem está online é do Admin, 30/11/2026); a presença
        # dele continua sendo registrada normalmente acima, para o painel do Admin
        resposta = {"online": sorted(on) if eh_admin() else [uid], "intervalo": presenca.INTERVALO, "codigo": codigo}
        if eh_admin():
            resposta["visto"] = {str(i["id"]): i["visto"] for i in presenca.equipe(g.con, pres, momento, on, True)}
        return resposta

    @app.post("/notificacoes/lidas")
    def notificacoes_lidas():
        n = gestao.marcar_lidas(g.con, g.usuario, agora())
        return {"marcadas": n}

    @app.get("/ajuda")
    def ajuda():
        return render_template("ajuda.html", secoes=tutorial.SECOES)

    @app.get("/ajuda/pdf")
    def ajuda_pdf():
        pdf = tutorial.gerar_pdf(VERSAO)
        return send_file(io.BytesIO(pdf), mimetype="application/pdf", as_attachment=True,
                         download_name="Tutorial_Sistema_Despesas.pdf", max_age=0)

    @app.get("/como-baixar")
    def como_baixar():
        atual = guia_erp.aba(request.args.get("aba", ""))
        return render_template("como_baixar.html", abas=guia_erp.ABAS, atual=atual,
                               caminho_lanc=guia_erp.CAMINHO_LANCAMENTOS, fonte=guia_erp.FONTE)

    def _filtros_acessos():
        f = {k: (request.args.get(k) or "").strip() for k in ("de", "ate", "nome", "evento", "departamento")}
        where, args = [], []
        if f["de"]:
            where.append("a.data_hora >= ?")
            args.append(f["de"])
        if f["ate"]:
            where.append("a.data_hora <= ?")
            args.append(f["ate"] + " 23:59:59")
        if f["nome"]:
            where.append("a.nome LIKE ?")
            args.append(f"%{f['nome']}%")
        if f["evento"] in auth.EVENTOS:
            where.append("a.evento = ?")
            args.append(f["evento"])
        if f["departamento"]:
            where.append("a.departamento = ?")
            args.append(f["departamento"])
        return f, (" WHERE " + " AND ".join(where)) if where else "", args

    SQL_ACESSOS = "FROM acessos a LEFT JOIN departamentos d ON d.codigo = a.departamento"

    @app.get("/acessos")
    def acessos():
        registrar_aba("Logs de Acesso")
        f, where, args = _filtros_acessos()
        total = g.con.execute(f"SELECT COUNT(*) n {SQL_ACESSOS}{where}", args).fetchone()["n"]
        paginas = max(1, math.ceil(total / POR_PAGINA))
        pagina = min(max(1, request.args.get("pagina", 1, type=int)), paginas)
        linhas = g.con.execute(f"SELECT a.*, d.nome dep_nome, d.sigla dep_sigla {SQL_ACESSOS}{where} "
                               "ORDER BY a.id DESC LIMIT ? OFFSET ?",
                               args + [POR_PAGINA, (pagina - 1) * POR_PAGINA]).fetchall()
        return render_template("acessos.html", linhas=linhas, filtros=f, eventos=auth.EVENTOS, total=total,
                               pagina=pagina, paginas=paginas, deps=gestao.departamentos(g.con))

    @app.get("/acessos.csv")
    def acessos_csv():
        _f, where, args = _filtros_acessos()
        saida = io.StringIO()
        w = csv.writer(saida, delimiter=";")
        w.writerow(["Id", "Data/hora", "Evento", "Usuário", "Departamento", "IP", "Computador", "Ação/Detalhe"])
        for r in g.con.execute(f"SELECT a.*, d.nome dep_nome {SQL_ACESSOS}{where} ORDER BY a.id", args):
            dep = r["dep_nome"] or ("Admin" if r["departamento"] == "ADMIN" else "")
            w.writerow([r["id"], data_br(r["data_hora"]), auth.ROTULOS.get(r["evento"], r["evento"]), r["nome"] or "",
                        dep, r["ip"] or "", r["maquina"] or "", r["detalhe"] or ""])
        nome_arq = f"acessos_{agora():%Y%m%d_%H%M%S}.csv"
        return Response("﻿" + saida.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename={nome_arq}"})

    @app.route("/minha-senha", methods=["GET", "POST"])
    def minha_senha():
        obrigatoria = bool(g.usuario["trocar_senha"])
        erro = None
        if request.method == "POST":
            if not auth.conferir_senha_usuario(g.con, g.usuario["id"], request.form.get("atual", "")):
                registrar(auth.LOGIN_FALHA, detalhe="senha atual incorreta ao tentar trocar a senha")
                erro = "Senha atual incorreta."
            elif request.form.get("senha", "") == request.form.get("atual", ""):
                erro = "A nova senha precisa ser diferente da atual."
            else:
                try:
                    auth.definir_senha_usuario(g.con, g.usuario["id"], request.form.get("senha", ""),
                                               request.form.get("confirmacao", ""), cofre=cofre_senhas)
                except auth.SenhaInvalida as exc:
                    erro = str(exc)
                else:
                    registrar(auth.SENHA_ALTERADA, detalhe="trocada pelo próprio usuário"
                                                           + (" (senha temporária)" if obrigatoria else ""))
                    session["senha_versao"] = g.usuario["senha_versao"] + 1
                    flash("Senha alterada.", "sucesso")
                    return redirect(url_for("painel"))
        return render_template("senha.html", erro=erro, minimo=auth.TAMANHO_MINIMO_SENHA, obrigatoria=obrigatoria)

    # ------------------------------------------------------------------ foto de perfil (30/11/2026)
    @app.get("/perfil")
    def perfil():
        registrar_aba("Meu perfil")
        return render_template("perfil.html", fotos=fotos.FOTOS, atual=g.usuario["foto"] or "")

    @app.post("/perfil/foto")
    def perfil_foto():
        try:
            novo = fotos.salvar(g.con, g.usuario["id"], request.form.get("foto", ""))
        except fotos.ErroFoto as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.USUARIO, detalhe=f"Alterou a própria foto de perfil: {fotos.nome(novo)}")
            flash("Foto de perfil atualizada." if novo else "Voltou a usar as iniciais do nome.", "sucesso")
        return redirect(url_for("perfil"))

    @app.post("/senhas/<int:uid>/foto")
    def usuario_foto(uid: int):
        u = g.con.execute("SELECT * FROM usuarios WHERE id = ? AND excluido_em IS NULL", (uid,)).fetchone()
        if u is None:
            abort(404)
        try:
            novo = fotos.salvar(g.con, uid, request.form.get("foto", ""))
        except fotos.ErroFoto as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.USUARIO, detalhe=f"Alterou a foto de perfil de {u['login']}: {fotos.nome(novo)}")
            flash(f"Foto de {u['nome']}: {fotos.nome(novo).lower()}.", "sucesso")
        return redirect(url_for("senhas") + "#usuarios")

    # ------------------------------------------------------------------ Conciliação de Despesas: linhas, baixas, regras, trava
    def em_transacao(funcao, *args, **kw):
        g.con.execute("BEGIN IMMEDIATE")
        try:
            r = funcao(*args, **kw)
            g.con.execute("COMMIT")
            return r
        except Exception:
            g.con.execute("ROLLBACK")
            raise

    def cnpj_despesas() -> str:
        empresas = empresas_com_base()
        cnpj = request.values.get("cnpj") or (empresas[0]["cnpj"] if empresas else "")
        if empresas and cnpj not in {e["cnpj"] for e in empresas}:
            abort(404)
        return cnpj

    def voltar_linhas(cnpj: str, comp: str, **extra):
        return redirect(url_for("despesas_linhas", cnpj=cnpj, competencia=comp, **extra))

    @app.get("/despesas/linhas")
    def despesas_linhas():
        registrar_aba("Conciliação de Despesas - linhas")
        cnpj = cnpj_despesas()
        comps = despesas_dados.competencias(g.con, cnpj) if cnpj else []
        f = {k: (request.args.get(k) or "").strip() for k in ("competencia", "busca", "natureza", "situacao", "rapido")}
        if not f["competencia"] and comps:
            f["competencia"] = comps[0]
        movs = []
        if f["rapido"] in ("SEM_DESPESA", "DIVERGENTES"):
            sit = "SEM_DESPESA" if f["rapido"] == "SEM_DESPESA" else "DIVERGENTE"
            movs = despesas_dados.movimentos(g.con, cnpj, f["competencia"], sit, f["busca"])
            for m in movs:
                m["candidatos"] = despesas_dados.candidatos(g.con, m)
        lista = despesas_dados.linhas(g.con, cnpj, f["competencia"], f["busca"], f["natureza"], f["situacao"],
                                      f["rapido"] if f["rapido"] in ("ABERTAS", "PAGAS") else "")
        todas = despesas_dados.linhas(g.con, cnpj, f["competencia"])
        contagem = {
            "ABERTAS": sum(1 for l in todas if not l["data_baixa"]),
            "PAGAS": sum(1 for l in todas if l["data_baixa"]),
            "SEM_DESPESA": len(despesas_dados.movimentos(g.con, cnpj, f["competencia"], "SEM_DESPESA")),
            "DIVERGENTES": len(despesas_dados.movimentos(g.con, cnpj, f["competencia"], "DIVERGENTE"))}
        dias, tol = despesas_dados.parametros_conciliacao(g.con)
        return render_template("despesas_linhas.html", cnpj=cnpj, empresas=empresas_com_base(), comps=comps, filtros=f,
                               lista=lista, movs=movs, totais=despesas_dados.totais(lista), contagem=contagem,
                               rapidos=despesas_dados.FILTROS_RAPIDOS, comp_br=despesas_dados.comp_br,
                               naturezas=sorted({l["natureza"] for l in todas if l["natureza"]}),
                               situacoes=sorted({l["situacao"] for l in todas if l["situacao"]}),
                               fechada=bool(f["competencia"]) and despesas_dados.competencia_fechada(g.con, cnpj, f["competencia"]),
                               pode_travar=pode_coordenar("CONTABIL"), dias=dias, tol=tol, dec=despesas_dados.dec,
                               eventos_comp=g.con.execute("SELECT * FROM competencia_eventos WHERE cnpj = ? AND competencia = ? "
                                                          "ORDER BY id DESC LIMIT 5", (cnpj, f["competencia"])).fetchall())

    @app.post("/despesas/vincular")
    def despesas_vincular():
        cnpj, comp = request.form.get("cnpj", ""), request.form.get("competencia", "")
        lid, mid = request.form.get("linha_id", type=int), request.form.get("movimento_id", type=int)
        try:
            em_transacao(despesas_dados.vincular_manual, g.con, lid, mid)
        except despesas_dados.ErroDespesas as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.DESPESAS, detalhe=f"Vinculou à mão o pagamento nº {mid} à despesa nº {lid} ({despesas_dados.comp_br(comp)})")
            flash("Pagamento vinculado à despesa.", "sucesso")
        return voltar_linhas(cnpj, comp, rapido=request.form.get("rapido", ""))

    @app.post("/despesas/desvincular")
    def despesas_desvincular():
        cnpj, comp = request.form.get("cnpj", ""), request.form.get("competencia", "")
        lid = request.form.get("linha_id", type=int)
        try:
            em_transacao(despesas_dados.desvincular, g.con, lid)
        except despesas_dados.ErroDespesas as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.DESPESAS, detalhe=f"Desvinculou a baixa da despesa nº {lid} ({despesas_dados.comp_br(comp)})")
            flash("Baixa desfeita: a despesa voltou para em aberto.", "sucesso")
        return voltar_linhas(cnpj, comp)

    @app.post("/despesas/conciliar")
    def despesas_conciliar():
        cnpj, comp = request.form.get("cnpj", ""), request.form.get("competencia", "")
        try:
            despesas_dados.exigir_abertas(g.con, cnpj, [comp])
            r = em_transacao(despesas_dados.conciliar, g.con, cnpj, comp)
        except despesas_dados.ErroDespesas as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.DESPESAS, detalhe=f"Conciliou {despesas_dados.comp_br(comp)}: {r['casados']} casados, "
                                             f"{r['divergentes']} divergentes, {r['sem_despesa']} sem despesa")
            flash(f"Conciliação: {r['casados']} casado(s), {r['divergentes']} divergente(s), {r['sem_despesa']} sem despesa.",
                  "sucesso")
        return voltar_linhas(cnpj, comp)

    @app.post("/despesas/competencia")
    def despesas_competencia():
        cnpj, comp = request.form.get("cnpj", ""), request.form.get("competencia", "")
        if not pode_coordenar("CONTABIL"):
            negar("fechar/reabrir competência do Conciliação de Despesas")
        acao, motivo = request.form.get("acao", ""), request.form.get("motivo", "")
        try:
            if acao == "fechar":
                em_transacao(despesas_dados.fechar, g.con, cnpj, comp, g.nome, motivo, agora())
            elif acao == "reabrir":
                em_transacao(despesas_dados.reabrir, g.con, cnpj, comp, g.nome, motivo, agora())
            else:
                abort(400)
        except despesas_dados.ErroDespesas as exc:
            flash(str(exc), "erro")
        else:
            verbo = "Fechou" if acao == "fechar" else "Reabriu"
            registrar(auth.DESPESAS, detalhe=f"{verbo} a competência {despesas_dados.comp_br(comp)}"
                                             + (f": {motivo.strip()[:120]}" if motivo.strip() else ""))
            flash(f"Competência {despesas_dados.comp_br(comp)} {'fechada' if acao == 'fechar' else 'reaberta'}.", "sucesso")
        return voltar_linhas(cnpj, comp)

    @app.get("/despesas/exportar.xlsx")
    def despesas_exportar():
        cnpj, comp = cnpj_despesas(), request.args.get("competencia", "")
        try:
            dados = despesas_dados.exportar_excel(g.con, cnpj, comp, modelo, f"{g.nome} em {agora():%d/%m/%Y %H:%M}",
                                                 execs.caminho_arquivo)
        except despesas_dados.ErroDespesas as exc:
            flash(str(exc), "erro")
            return voltar_linhas(cnpj, comp)
        nome = f"Conciliacao_Despesas_{cnpj}_{comp}.xlsx"
        registrar(auth.DESPESAS, detalhe=f"Exportou {nome}")
        return send_file(io.BytesIO(dados), as_attachment=True, download_name=nome, max_age=0,
                         mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    @app.route("/despesas/movimento", methods=["GET", "POST"])
    def despesas_movimento():
        cnpj = cnpj_despesas()
        resumo = None
        if request.method == "POST":
            a = request.files.get("arquivo")
            try:
                if not a or not a.filename.lower().endswith((".xlsx", ".xls")):
                    raise despesas_dados.ErroDespesas("Envie o movimento bancário em .xlsx ou .xls.")
                resumo = em_transacao(despesas_dados.importar_movimento, g.con, cnpj, a.read(), Path(a.filename).name,
                                      g.nome, agora())
            except despesas_dados.ErroDespesas as exc:
                flash(str(exc), "erro")
            else:
                registrar(auth.DESPESAS, detalhe=f"Importou o movimento bancário {Path(a.filename).name}: "
                                                 f"{resumo['novos']} novos, {resumo['atualizados']} atualizados, "
                                                 f"{resumo['mantidos']} mantidos, {resumo['casados']} casados")
        else:
            registrar_aba("Conciliação de Despesas - movimento bancário")
        comp = (resumo or {}).get("competencias", [""])[-1] if resumo else (request.args.get("competencia") or "")
        dias, tol = despesas_dados.parametros_conciliacao(g.con)
        return render_template("despesas_movimento.html", cnpj=cnpj, resumo=resumo, dias=dias, tol=tol,
                               pode_param=pode_coordenar("CONTABIL"), comp_br=despesas_dados.comp_br,
                               lista=despesas_dados.movimentos(g.con, cnpj, comp, request.args.get("situacao", ""),
                                                               request.args.get("busca", ""))[:500],
                               comps=despesas_dados.competencias(g.con, cnpj), comp=comp, dec=despesas_dados.dec,
                               situacao=request.args.get("situacao", ""), busca=request.args.get("busca", ""))

    @app.post("/despesas/parametros")
    def despesas_parametros():
        if not pode_coordenar("CONTABIL"):
            negar("parâmetros da conciliação")
        try:
            despesas_dados.salvar_parametros_conciliacao(g.con, request.form.get("dias", ""), request.form.get("tolerancia", ""))
        except despesas_dados.ErroDespesas as exc:
            flash(str(exc), "erro")
        else:
            d, t = despesas_dados.parametros_conciliacao(g.con)
            registrar(auth.DESPESAS, detalhe=f"Conciliação: janela ±{d} dias úteis, tolerância R$ {t}")
            flash("Parâmetros da conciliação salvos.", "sucesso")
        return redirect(url_for("despesas_movimento"))

    @app.route("/despesas/regras", methods=["GET", "POST"])
    def despesas_regras():
        cnpj = cnpj_despesas()
        if request.method == "POST":
            try:
                em_transacao(despesas_dados.salvar_regra, g.con, request.form.get("termo", ""),
                             request.form.get("categoria", ""), request.form.get("descricao", ""), g.nome, agora())
            except despesas_dados.ErroDespesas as exc:
                flash(str(exc), "erro")
            else:
                registrar(auth.DESPESAS, detalhe=f"Salvou a regra De-Para '{request.form.get('termo', '').strip()}'")
                flash("Regra salva. Vale nas próximas importações (ou use Reaplicar).", "sucesso")
            return redirect(url_for("despesas_regras"))
        registrar_aba("Conciliação de Despesas - regras De-Para")
        return render_template("despesas_regras.html", cnpj=cnpj, regras=despesas_dados.regras(g.con, so_ativas=False),
                               comps=despesas_dados.competencias(g.con, cnpj), comp_br=despesas_dados.comp_br)

    @app.post("/despesas/regras/<int:rid>/alternar")
    def despesas_regra_alternar(rid: int):
        g.con.execute("UPDATE regras_historico SET ativa = 1 - ativa WHERE id = ?", (rid,))
        registrar(auth.DESPESAS, detalhe=f"Ativou/desativou a regra De-Para nº {rid}")
        return redirect(url_for("despesas_regras"))

    @app.post("/despesas/regras/reaplicar")
    def despesas_regras_reaplicar():
        cnpj, comp = cnpj_despesas(), request.form.get("competencia", "")
        try:
            n = em_transacao(despesas_dados.reaplicar_regras, g.con, cnpj, comp)
        except despesas_dados.ErroDespesas as exc:
            flash(str(exc), "erro")
        else:
            registrar(auth.DESPESAS, detalhe=f"Reaplicou as regras De-Para em {despesas_dados.comp_br(comp)} ({n} registros)")
            flash(f"Regras reaplicadas em {n} registro(s) de {despesas_dados.comp_br(comp)}.", "sucesso")
        return redirect(url_for("despesas_regras"))

    # ------------------------------------------------------------------ execuções (Fase 2)
    def carregar_execucao(eid: int):
        exe = g.con.execute("SELECT * FROM execucoes WHERE id = ?", (eid,)).fetchone()
        if exe is None:
            abort(404)
        return exe

    def evento(acao: str, eid: Optional[int], detalhe: str = "") -> None:
        execucoes.registrar_evento(g.con, acao, g.nome, ip_cliente(), eid, detalhe, agora())

    @app.route("/execucoes/nova", methods=["GET", "POST"])
    def nova_execucao():
        erro = None
        if request.method == "POST":
            try:
                eid = execs.criar(g.con, request.files.getlist("arquivos"), g.nome, ip_cliente())
            except execucoes.ErroEnvio as exc:
                erro = str(exc)
            else:
                return redirect(url_for("ver_execucao", eid=eid))
        return render_template("nova.html", erro=erro, extensoes=", ".join(sorted(execucoes.EXTENSOES)))

    @app.get("/execucoes/<int:eid>")
    def ver_execucao(eid: int):
        exe = carregar_execucao(eid)
        analise = json.loads(exe["analise"]) if exe["analise"] else None
        entradas = g.con.execute("SELECT * FROM execucao_arquivos WHERE execucao_id = ? AND papel = 'ENTRADA' "
                                 "ORDER BY id", (eid,)).fetchall()
        saidas = g.con.execute("SELECT * FROM execucao_arquivos WHERE execucao_id = ? AND papel = 'SAIDA' "
                               "ORDER BY tipo, nome", (eid,)).fetchall()
        comps = g.con.execute("SELECT * FROM execucao_competencias WHERE execucao_id = ? ORDER BY id",
                              (eid,)).fetchall()
        trilha = g.con.execute("SELECT * FROM eventos WHERE execucao_id = ? ORDER BY id", (eid,)).fetchall()
        cnpj_padrao, versoes = None, {}
        if exe["status"] == "ANALISADO" and analise:
            nos_arquivos = analise["empresas_nos_arquivos"]
            cnpj_padrao = (nos_arquivos[0] if len(nos_arquivos) == 1 else
                           next(iter(analise["empresas"])) if len(analise["empresas"]) == 1 else None)
            for c in analise["empresas"]:
                versoes[c] = execs.versoes_existentes(g.con, c, analise["competencias"])
        return render_template("execucao.html", exe=exe, analise=analise, entradas=entradas, saidas=saidas,
                               comps=comps, trilha=trilha, cnpj_padrao=cnpj_padrao, versoes=versoes,
                               opcoes=execucoes.OPCOES, avisos=json.loads(exe["avisos"] or "[]"),
                               competencias_sel=json.loads(exe["competencias"] or "[]"),
                               progresso=execs.progresso(eid) if exe["status"] in ("FILA", "PROCESSANDO") else None)

    @app.post("/execucoes/<int:eid>/gerar")
    def gerar_execucao(eid: int):
        carregar_execucao(eid)
        opcoes = {campo: campo in request.form for campo, _ in execucoes.OPCOES}
        try:
            execs.enfileirar(g.con, eid, request.form.get("cnpj", ""), request.form.getlist("competencias"),
                             opcoes, g.nome, ip_cliente())
        except execucoes.ErroEnvio as exc:
            flash(str(exc), "erro")
        return redirect(url_for("ver_execucao", eid=eid))

    @app.get("/execucoes/<int:eid>/arquivos/<int:arq_id>")
    def baixar_arquivo(eid: int, arq_id: int):
        arq = g.con.execute("SELECT * FROM execucao_arquivos WHERE id = ? AND execucao_id = ?",
                            (arq_id, eid)).fetchone()
        if arq is None:
            abort(404)
        try:
            caminho = execs.caminho_arquivo(eid, arq["caminho"])
        except PermissionError:
            abort(404)
        if not caminho.is_file():
            abort(404)
        evento("DOWNLOAD", eid, arq["nome"])
        return send_file(caminho, as_attachment=True, download_name=arq["nome"], max_age=0)

    @app.get("/execucoes/<int:eid>/zip")
    def baixar_zip(eid: int):
        exe = carregar_execucao(eid)
        papel = "ENTRADA" if request.args.get("papel") == "entrada" else "SAIDA"
        arqs = g.con.execute("SELECT * FROM execucao_arquivos WHERE execucao_id = ? AND papel = ? ORDER BY caminho",
                             (eid, papel)).fetchall()
        if not arqs:
            abort(404)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            for a in arqs:
                caminho = execs.caminho_arquivo(eid, a["caminho"])
                if caminho.is_file():
                    # saída: <AAAA-MM>/arquivo ; entrada: arquivo
                    z.write(caminho, f"{a['tipo']}/{a['nome']}" if papel == "SAIDA" and a["tipo"] else a["nome"])
        buffer.seek(0)
        sufixo = "entrada" if papel == "ENTRADA" else "resultado"
        nome = f"Despesas_{exe['cnpj'] or 'execucao'}_exec{eid:06d}_{sufixo}.zip"
        evento("DOWNLOAD", eid, f"{nome} ({len(arqs)} arquivos)")
        return send_file(buffer, mimetype="application/zip", as_attachment=True, download_name=nome, max_age=0)

    # ------------------------------------------------------------------ conferência (Fase 3)
    def carregar_conferencia(eid: int, comp: str):
        exe = carregar_execucao(eid)
        if exe["status"] != "CONCLUIDO" or not re.fullmatch(r"\d{4}-\d{2}", comp):
            abort(404)
        arq = g.con.execute("SELECT * FROM execucao_arquivos WHERE execucao_id = ? AND papel = 'SAIDA' AND tipo = ? "
                            "AND nome LIKE 'Conferencia%' ORDER BY id DESC LIMIT 1", (eid, comp)).fetchone()
        if arq is None:
            abort(404)
        caminho = execs.caminho_arquivo(eid, arq["caminho"])
        if not caminho.is_file() or execucoes.sha256(caminho) != arq["sha256"]:
            abort(409, "O arquivo de conferência foi alterado ou removido depois de gerado.")
        mm, aaaa = comp[5:], comp[:4]
        info = g.con.execute("SELECT * FROM execucao_competencias WHERE execucao_id = ? AND competencia = ?",
                             (eid, f"{mm}/{aaaa}")).fetchone()
        return exe, info, conferencia.ler(caminho)

    @app.get("/execucoes/<int:eid>/conferencia/<comp>")
    def ver_conferencia(eid: int, comp: str):
        exe, info, conf = carregar_conferencia(eid, comp)
        aba = request.args.get("aba", "Resumo")
        if aba != "Resumo" and conf.tabela(aba) is None:
            aba = "Resumo"
        filtros = {k: (request.args.get(k) or "").strip() for k in ("destino", "status", "busca")}
        tabela = conf.tabela(aba)
        linhas = conferencia.filtrar_linhas(tabela, **filtros) if tabela else []
        return render_template("conferencia.html", exe=exe, info=info, conf=conf, comp=comp, aba=aba, tabela=tabela,
                               linhas=linhas, filtros=filtros, abas=conferencia.ABAS)

    @app.get("/execucoes/<int:eid>/conferencia/<comp>/pdf")
    def conferencia_pdf(eid: int, comp: str):
        exe, info, conf = carregar_conferencia(eid, comp)
        mm, aaaa = comp[5:], comp[:4]
        versao = f" · versão {info['versao']}" if info else ""
        titulo = f"Conferência {mm}/{aaaa}{versao}"
        empresa = g.con.execute("SELECT nome FROM empresas WHERE cnpj = ?", (exe["cnpj"],)).fetchone()
        subtitulo = (f"{empresa['nome'] if empresa else ''} · CNPJ {util.formata_cnpj(exe['cnpj'])} · "
                     f"Execução nº {eid:06d} gerada por {exe['processado_por']} em {data_br(exe['concluido_em'])}")
        rodape = (f"PDF emitido por {g.nome} em {agora():%d/%m/%Y %H:%M} · fonte: {conf.arquivo.name} · "
                  f"motor v{exe['versao_motor']}")
        pdf = conferencia.gerar_pdf(conf, titulo, subtitulo, rodape)
        nome = f"Conferencia_{exe['cnpj']}_{comp}" + (f"_v{info['versao']}" if info else "") + ".pdf"
        evento("DOWNLOAD", eid, nome)
        inline = request.args.get("ver") == "1"
        return send_file(io.BytesIO(pdf), mimetype="application/pdf", as_attachment=not inline, download_name=nome,
                         max_age=0)

    # ------------------------------------------------------------------ De-Para manual (Fase 4)
    def empresas_com_base():
        return [e for e in g.con.execute("SELECT * FROM empresas WHERE ativa = 1 ORDER BY nome").fetchall()
                if (pasta_base / e["cnpj"] / "plano_contas.csv").exists()]

    @app.get("/depara")
    def ver_depara():
        empresas = empresas_com_base()
        if not empresas:
            return render_template("depara.html", empresas=[], tabelas=depara.TABELAS)
        cnpj = request.args.get("cnpj") or empresas[0]["cnpj"]
        if cnpj not in {e["cnpj"] for e in empresas}:
            abort(404)
        tabela = request.args.get("tabela", "fornecedores")
        if tabela not in depara.TABELAS:
            tabela = "fornecedores"
        t = depara.ler(pasta_base, cnpj, tabela)
        plano = depara.Plano(pasta_base, cnpj)
        editar = request.args.get("editar", type=int)
        excluir = request.args.get("excluir", type=int)
        if editar is not None and not 0 <= editar < len(t.linhas):
            editar = None
        if excluir is not None and not 0 <= excluir < len(t.linhas):
            excluir = None
        historico = g.con.execute("SELECT * FROM depara_alteracoes WHERE cnpj = ? AND tabela = ? ORDER BY id DESC "
                                  "LIMIT 50", (cnpj, t.definicao.chave)).fetchall()
        return render_template("depara.html", empresas=empresas, cnpj=cnpj, tabela=tabela, t=t, plano=plano,
                               editar=editar, excluir=excluir, historico=historico, tabelas=depara.TABELAS,
                               loads=json.loads, form=session.pop("depara_form", None))

    @app.post("/depara")
    def salvar_depara():
        cnpj, tabela = request.form.get("cnpj", ""), request.form.get("tabela", "")
        if cnpj not in {e["cnpj"] for e in empresas_com_base()}:
            abort(404)
        acao = request.form.get("acao", "")
        indice = request.form.get("indice", type=int)
        campos = {k: request.form.get(k, "") for k in ("documento", "nome", "natureza", "conta", "observacao")}
        destino = {"cnpj": cnpj, "tabela": tabela}
        try:
            msg = depara.alterar(g.con, pasta_base, cnpj, tabela, acao, request.form.get("sha", ""), indice, campos,
                                 g.nome, ip_cliente(), agora())
        except depara.ErroDePara as exc:
            flash(str(exc), "erro")
            if acao != "EXCLUIR":
                session["depara_form"] = campos  # devolve o que foi digitado
                if acao == "ALTERAR" and indice is not None:
                    destino["editar"] = indice
        else:
            flash(msg, "sucesso")
        return redirect(url_for("ver_depara", **destino))

    @app.errorhandler(409)
    def erro_409(exc):
        return render_template("erro.html", titulo="Arquivo alterado", mensagem=exc.description), 409

    @app.get("/historico")
    def historico():
        status = request.args.get("status", "")
        comp = (request.args.get("competencia") or "").strip()
        where, args = [], []
        if status in execucoes.STATUS_ROTULO:
            where.append("e.status = ?")
            args.append(status)
        if comp:
            where.append("e.competencias LIKE ?")
            args.append(f'%"{comp}"%')
        cond = (" WHERE " + " AND ".join(where)) if where else ""
        total = g.con.execute(f"SELECT COUNT(*) n FROM execucoes e{cond}", args).fetchone()["n"]
        paginas = max(1, math.ceil(total / 50))
        pagina = min(max(1, request.args.get("pagina", 1, type=int)), paginas)
        lista = g.con.execute(f"SELECT e.* FROM execucoes e{cond} ORDER BY e.id DESC LIMIT 50 OFFSET ?",
                              args + [(pagina - 1) * 50]).fetchall()
        vigentes = g.con.execute("SELECT c.*, e.processado_por, e.concluido_em FROM execucao_competencias c "
                                 "JOIN execucoes e ON e.id = c.execucao_id WHERE c.vigente = 1 "
                                 "ORDER BY substr(c.competencia, 4, 4) DESC, substr(c.competencia, 1, 2) DESC").fetchall()
        return render_template("historico.html", lista=lista, vigentes=vigentes, total=total, pagina=pagina,
                               paginas=paginas, filtros={"status": status, "competencia": comp},
                               status_rotulo=execucoes.STATUS_ROTULO, loads=json.loads)

    def acao_log(r) -> str:
        """Texto da coluna 'Ação/Aba acessada' do log."""
        detalhe = r["detalhe"] or ""
        if r["evento"] == auth.ACESSOU_ABA:
            return f"Acessou aba {detalhe}"
        if r["evento"] in (auth.ROTINA, auth.GANCHO, auth.USUARIO, auth.EMPRESA, auth.OBRIGACAO, auth.TAREFA, auth.DESPESAS):
            return detalhe
        if r["evento"] == auth.LOGIN_OK:
            return "Entrou no sistema"
        if r["evento"] == auth.LOGOUT:
            return "Saiu do sistema"
        rotulo = auth.ROTULOS.get(r["evento"], r["evento"])
        return f"{rotulo}: {detalhe}" if detalhe else rotulo

    def usuario_log(r) -> str:
        dep = r["dep_sigla"] if "dep_sigla" in r.keys() and r["dep_sigla"] else (
            "Admin" if r["departamento"] == "ADMIN" else None)
        return gestao.rotulo_usuario(r["nome"], dep)

    app.jinja_env.globals.update(doc_fmt=carteira.formata_documento, eh_servidor=eh_servidor, modulos=gestao.MODULOS, icone=icones.icone,
                                 acao_log=acao_log, usuario_log=usuario_log, versao_sistema=VERSAO_SISTEMA)
    return app
