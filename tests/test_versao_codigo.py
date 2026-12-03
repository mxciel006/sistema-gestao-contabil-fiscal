"""Versão em execução em /saude e no sinal de presença (atualização automática do servidor)."""
from pathlib import Path

import pytest

from sistema_web import versao_codigo as v

HASH = "0123456789abcdef0123456789abcdef01234567"


def test_commit_atual_ref_solta_empacotada_e_solto(tmp_path):
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n")
    assert v.commit_atual(tmp_path) == ""
    (git / "packed-refs").write_text("# pack\n" + HASH + " refs/heads/main\n")
    assert v.commit_atual(tmp_path) == HASH[:12]
    (git / "refs" / "heads" / "main").write_text("f" * 40 + "\n")
    assert v.commit_atual(tmp_path) == "f" * 12
    (git / "HEAD").write_text(HASH + "\n")
    assert v.commit_atual(tmp_path) == HASH[:12]
    assert v.commit_atual(tmp_path / "nao_existe") == ""


def test_situacao_da_atualizacao_sem_o_detalhe(tmp_path):
    assert v.atualizacao(tmp_path) is None
    (tmp_path / "logs").mkdir()
    # o PowerShell 5.1 grava UTF-8 com BOM
    (tmp_path / "logs" / "atualizacao_estado.json").write_text(
        '{"situacao": "RECUSADA", "commit": "%s", "detalhe": "C:\\\\interno"}' % HASH, encoding="utf-8-sig")
    assert v.atualizacao(tmp_path) == {"situacao": "RECUSADA", "commit": HASH[:12]}


@pytest.mark.skipif(not (Path(__file__).resolve().parent.parent / ".git").exists(), reason="fora de um repositório git")
def test_repositorio_real():
    assert len(v.commit_atual(Path(__file__).resolve().parent.parent)) == 12
