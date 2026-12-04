"""Popula um banco de DEMONSTRAÇÃO com dados 100% fictícios.

Uso:
    python seed_demo.py            # cria dados_sistema/sistema.db (recusa se já existir)
    python seed_demo.py --recriar  # apaga o banco de demonstração e cria de novo

Cria: usuários (Admin, coordenadores e colaboradores dos 3 setores), 8 empresas fictícias com regime, UF e setores
atendidos, sócios, contas bancárias, carteira (responsável por setor), esteira do Contábil, obrigações e Fechamento
Fiscal, feriados nacionais, tarefas da competência em trabalho (algumas etapas já concluídas), POPs de exemplo e a
base de conhecimento da empresa de demonstração (copiada de exemplos/base_demo) e, na aba Análise, 12 meses de
Balancete, Razão e extrato OFX fictícios de 2 empresas (gerados por exemplos/analise_demo.py).

Todos os CNPJs/CPFs são inventados (dígitos verificadores válidos só para passar nas validações). Qualquer semelhança
com pessoas ou empresas reais é coincidência.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
sys.path.insert(0, str(RAIZ))

from sistema_web import servidor  # noqa: E402,F401  (carrega o .env, se existir)
from sistema_web import (bancos_extrato, carteira, cofre, db, etapas, fiscal_carga, gestao,  # noqa: E402
                         lucros, perfil_fiscal, pops_carga, tarefas)

QUEM = "Carga de demonstração"

# login, nome, perfil, departamento, coordenador
USUARIOS = [
    ("admin", "Ana Admin", "ADMIN", "", False),
    ("carla", "Carla Contábil", "COLABORADOR", "CONTABIL", True),
    ("caio", "Caio Contábil", "COLABORADOR", "CONTABIL", False),
    ("fabio", "Fábio Fiscal", "COLABORADOR", "FISCAL", True),
    ("flavia", "Flávia Fiscal", "COLABORADOR", "FISCAL", False),
    ("diego", "Diego DP", "COLABORADOR", "DP", False),
]

# cnpj, razão social, código, regime, UF, município, características fiscais, módulos (setores atendidos)
EMPRESAS = [
    ("12345678000195", "EMPRESA DEMO INDÚSTRIA LTDA", 1, "REAL", "MG", "BELO HORIZONTE",
     ["ICMS", "IPI", "EFD_ICMS_IPI"], "Escrita Fiscal, Contabilidade, Folha"),
    ("11222333000181", "COMÉRCIO EXEMPLO LTDA", 2, "SIMPLES", "MG", "CONTAGEM", ["ICMS"],
     "Escrita Fiscal, Contabilidade, Folha"),
    ("11444777000161", "CHAVEIRO EXEMPLO LTDA", 3, "SIMPLES", "SP", "SÃO PAULO", ["ICMS"],
     "Escrita Fiscal, Contabilidade"),
    ("98765432000198", "CONSULTORIA FICTÍCIA S.A.", 4, "PRESUMIDO", "SP", "CAMPINAS", [],
     "Escrita Fiscal, Contabilidade, Folha"),
    ("45678901000175", "TRANSPORTES IMAGINÁRIOS LTDA", 5, "PRESUMIDO", "MG", "UBERLÂNDIA", ["ICMS", "EFD_ICMS_IPI"],
     "Escrita Fiscal, Contabilidade, Folha"),
    ("24681357000140", "HOTEL EXEMPLO LTDA", 6, "REAL", "SP", "SÃO PAULO", [], "Escrita Fiscal, Contabilidade, Folha"),
    ("13579246000101", "PADARIA MODELO LTDA", 7, "SIMPLES", "MG", "BELO HORIZONTE", ["ICMS"], "Escrita Fiscal, Folha"),
    ("52998224000138", "MARIA EXEMPLO DESIGN MEI", 8, "SIMPLES", "MG", "BETIM", [], "Contabilidade"),
]

# empresa, nome, CPF/CNPJ, participação (%)
SOCIOS = [
    ("12345678000195", "JOÃO FICTÍCIO DA SILVA", "52998224725", "60"),
    ("12345678000195", "MARIA EXEMPLO SOUZA", "11144477735", "40"),
    ("11222333000181", "PEDRO MODELO SANTOS", "12345678909", "100"),
    ("98765432000198", "HOLDING DEMONSTRAÇÃO LTDA", "11444777000161", "70"),
    ("98765432000198", "LÚCIA TESTE OLIVEIRA", "98765432100", "30"),
    ("24681357000140", "CARLOS EXEMPLO PEREIRA", "39053344705", "50"),
    ("24681357000140", "BEATRIZ FICTÍCIA COSTA", "71428793860", "50"),
]

# empresa, nome da conta, banco, agência/conta
BANCOS = [
    ("12345678000195", "Banco Demo CC 1234-5", "Banco Demo S.A.", "0001 / 1234-5"),
    ("12345678000195", "Banco Digital Demo", "Banco Digital Demo", "0001 / 99887-1"),
    ("11222333000181", "Banco Demo CC 4321-0", "Banco Demo S.A.", "0001 / 4321-0"),
    ("98765432000198", "Cooperativa Exemplo", "Cooperativa de Crédito Exemplo", "3030 / 55555-5"),
    ("45678901000175", "Banco Demo CC 7777-7", "Banco Demo S.A.", "0002 / 7777-7"),
    ("24681357000140", "Banco Digital Demo", "Banco Digital Demo", "0001 / 10101-0"),
]

# setor -> {cnpj: login}
CARTEIRA = {
    "CONTABIL": {"12345678000195": "caio", "11222333000181": "caio", "11444777000161": "carla",
                 "98765432000198": "carla", "45678901000175": "caio", "24681357000140": "carla",
                 "52998224000138": "caio"},
    "FISCAL": {"12345678000195": "flavia", "11222333000181": "flavia", "11444777000161": "fabio",
               "98765432000198": "fabio", "45678901000175": "flavia", "24681357000140": "fabio",
               "13579246000101": "flavia"},
    "DP": {"12345678000195": "diego", "11222333000181": "diego", "98765432000198": "diego",
           "45678901000175": "diego", "24681357000140": "diego", "13579246000101": "diego"},
}


def _empresas(con, agora_txt: str) -> None:
    for cnpj, nome, cod, regime, uf, mun, cars, modulos in EMPRESAS:
        s = carteira.setores_dos_modulos(modulos)
        con.execute("INSERT INTO empresas (cnpj, nome, ativa, codigo, apelido, regime, modulos, setor_fiscal, "
                    "setor_contabil, setor_dp, atualizado_em) VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?) "
                    # a empresa da base de conhecimento já entra pelo db.inicializar
                    "ON CONFLICT(cnpj) DO UPDATE SET nome = excluded.nome, codigo = excluded.codigo, "
                    "apelido = excluded.apelido, regime = excluded.regime, modulos = excluded.modulos, "
                    "setor_fiscal = excluded.setor_fiscal, setor_contabil = excluded.setor_contabil, "
                    "setor_dp = excluded.setor_dp, atualizado_em = excluded.atualizado_em",
                    (cnpj, nome, cod, nome.split()[0].title(), regime, modulos, s["setor_fiscal"], s["setor_contabil"],
                     s["setor_dp"], agora_txt))
        perfil_fiscal.salvar_perfil(con, cnpj, uf, mun, cars)


def _usuarios(con, senha: str, cofre_senhas) -> dict:
    ids = {}
    for login, nome, perfil, dep, coord in USUARIOS:
        uid, _ = gestao.criar_usuario(con, login, nome, perfil, dep, senha, cofre=cofre_senhas)
        if coord:
            con.execute("UPDATE usuarios SET coordenador = 1 WHERE id = ?", (uid,))
        ids[login] = uid
    return ids


def _progresso(con, ids: dict, hoje: dt.date) -> int:
    """Conclui algumas etapas para a demonstração não começar 'zerada'."""
    feitas = 0
    for t in con.execute("SELECT t.* FROM tarefas t JOIN modelos_obrigacao m ON m.id = t.modelo_id "
                         "WHERE m.departamento = 'CONTABIL' AND t.arquivada_em IS NULL ORDER BY t.empresa").fetchall():
        tarefa = tarefas.tarefa(con, t["id"], hoje)
        if tarefa is None or not tarefa.get("responsavel_id"):
            continue
        dono = con.execute("SELECT * FROM usuarios WHERE id = ?", (tarefa["responsavel_id"],)).fetchone()
        for e in con.execute("SELECT * FROM tarefa_etapas WHERE tarefa_id = ? AND bancos = 0 ORDER BY ordem LIMIT 3",
                             (t["id"],)).fetchall():
            try:
                etapas.executar(con, tarefa, e["id"], "CONCLUIR", dono)
                feitas += 1
            except etapas.ErroEtapa:
                pass
    return feitas


def _analise(caminho: Path) -> int:
    """Gera Balancete, Razão e extrato OFX fictícios (exemplos/analise_demo.py) e importa na aba Análise."""
    sys.path.insert(0, str(RAIZ / "exemplos"))
    import analise_demo  # noqa: E402
    from sistema_web import analise, analise_leitores
    con = db.conectar(caminho)
    try:
        arquivos = analise_demo.gerar()
        for cnpj, nome, conteudo in arquivos:
            con.execute("BEGIN IMMEDIATE")
            analise.importar(con, cnpj, nome, conteudo, analise_leitores.ler(nome, conteudo), QUEM)
            con.execute("COMMIT")
        con.execute("BEGIN IMMEDIATE")
        for b in analise.contas_bancarias(con):     # liga a conta do OFX à conta contábil BANCO DEMO C/C
            analise.ligar_conta_contabil(con, b["id"], analise_demo.BANCO)
        con.execute("COMMIT")
        return len(arquivos)
    finally:
        con.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Banco de demonstração com dados fictícios")
    ap.add_argument("--dados", default=os.environ.get("SGCF_DADOS") or str(RAIZ / "dados_sistema"))
    ap.add_argument("--base", default=os.environ.get("SGCF_BASE") or str(RAIZ / "base"))
    ap.add_argument("--senha", default=os.environ.get("SGCF_DEMO_SENHA", "Demo@2026"),
                    help="senha de todos os usuários de demonstração (mín. 8 caracteres)")
    ap.add_argument("--recriar", action="store_true", help="apaga o banco de demonstração existente")
    a = ap.parse_args(argv)
    pasta, base = Path(a.dados), Path(a.base)
    caminho = pasta / "sistema.db"
    if caminho.exists() and not a.recriar:
        print(f"Já existe {caminho}. Use --recriar para apagar e criar de novo (só dados de demonstração!).")
        return 1
    if a.recriar and pasta.exists():
        shutil.rmtree(pasta)
    pasta.mkdir(parents=True, exist_ok=True)
    demo = RAIZ / "exemplos" / "base_demo"
    for sub in demo.iterdir():
        if not (base / sub.name).exists():
            shutil.copytree(sub, base / sub.name)

    db.inicializar(caminho, base)
    cofre_senhas = cofre.Cofre(pasta / "chave_senhas.key")
    hoje = dt.date.today()
    con = db.conectar(caminho)
    try:
        agora_txt = db.agora_txt()
        con.execute("BEGIN IMMEDIATE")
        ids = _usuarios(con, a.senha, cofre_senhas)
        _empresas(con, agora_txt)
        for emp, nome, doc, pct in SOCIOS:
            lucros.salvar_socio(con, emp, {"nome": nome, "documento": doc, "participacao": pct}, QUEM)
        for emp, nome, banco, ag in BANCOS:
            bancos_extrato.salvar(con, emp, {"nome": nome, "banco": banco, "agencia_conta": ag}, QUEM)
        con.execute("COMMIT")
        for dep, mapa in CARTEIRA.items():
            for cnpj, login in mapa.items():
                carteira.definir_responsavel(con, [cnpj], dep, ids[login], QUEM)
        # esteira do Contábil e obrigações do Fiscal (modelos genéricos do próprio sistema)
        con.execute("BEGIN IMMEDIATE")
        etapas.instalar_esteira_contabil(con, QUEM)
        fiscal_carga.carregar_modelos(con, QUEM, agora_txt)
        con.execute("UPDATE modelos_obrigacao SET ativo = 1 WHERE departamento = 'FISCAL'")
        con.execute("COMMIT")
        fiscal_carga.carregar_feriados(con, anos=(hoje.year, hoje.year + 1))
        r = fiscal_carga.converter_fechamento(con, QUEM, hoje)
        g = tarefas.gerar(con, tarefas.competencia_em_trabalho(con, hoje), QUEM)
        feitas = _progresso(con, ids, hoje)
        con.commit()
    finally:
        con.close()
    p = pops_carga.carregar(caminho, base)
    n_analise = _analise(caminho)

    print("Banco de demonstração criado em", caminho)
    print(f"  {len(USUARIOS)} usuários · {len(EMPRESAS)} empresas · {len(SOCIOS)} sócios · {len(BANCOS)} contas bancárias")
    print(f"  tarefas criadas: {r['criadas'] + g['criadas']} · etapas já concluídas: {feitas} · POPs: {p['novos']}")
    print(f"  aba Análise: {n_analise} arquivos fictícios importados (cópias em exemplos/analise_demo/)")
    print(f"  logins: {', '.join(u[0] for u in USUARIOS)}  (senha: a informada em --senha / SGCF_DEMO_SENHA)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
