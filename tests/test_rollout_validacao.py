"""Validação pareada: parsing de --modelo (rollout_dt) e a checagem do validacao_loop.sh."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.rollout_dt import parse_modelo

ROOT = Path(__file__).resolve().parents[1]


def test_parse_modelo():
    assert parse_modelo("dt_iter2=dt_iter2/model.pt@0.61") == ("dt_iter2", "dt_iter2/model.pt", 0.61)
    assert parse_modelo("a=x@y/model.pt@-0.2") == ("a", "x@y/model.pt", -0.2)


@pytest.mark.parametrize("spec", ["semigual@1", "a=model.pt", "a=@1", "a=m.pt@abc",
                                  "dt-best2=m.pt@1", "nothing=m.pt@1"])
def test_parse_modelo_rejeita(spec):
    with pytest.raises(ValueError):
        parse_modelo(spec)


def _repo_falso(tmp_path, com_modelos=True):
    (tmp_path / "scripts").mkdir()
    shutil.copy(ROOT / "scripts/validacao_loop.sh", tmp_path / "scripts")
    shutil.copy(ROOT / "scripts/rollout_dt.py", tmp_path / "scripts")
    (tmp_path / ".venv/bin").mkdir(parents=True)
    (tmp_path / ".venv/bin/python").write_text("#!/bin/sh\n")
    (tmp_path / ".venv/bin/python").chmod(0o755)
    (tmp_path / "ids.json").write_text(json.dumps({"test_ids": ["a", "b"]}))
    if com_modelos:
        for m in ("dt_best2", "dt_iter2", "dt_iter2_top3"):
            (tmp_path / m).mkdir()
            (tmp_path / m / "model.pt").write_text("x")


def _checar(tmp_path, *args):
    return subprocess.run(["bash", "scripts/validacao_loop.sh", "--checar", *args],
                          cwd=tmp_path, capture_output=True, text=True)


def test_checar_ok(tmp_path):
    _repo_falso(tmp_path)
    out = _checar(tmp_path, "ids.json", "0.61", "0.58")
    assert out.returncode == 0, out.stdout
    assert "FALHOU" not in out.stdout and "2 cenários" in out.stdout


def test_checar_pega_rtg_e_modelo_faltando(tmp_path):
    _repo_falso(tmp_path, com_modelos=False)
    out = _checar(tmp_path, "ids.json", "RTG_ITER2", "0.58")
    assert out.returncode == 1
    assert "FALHOU  RTG do dt_iter2" in out.stdout and "FALHOU  modelo dt_iter2/model.pt" in out.stdout
