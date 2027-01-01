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


def _repo_v3(tmp_path, maquina_host="pedro-300E5M-300E5L", com_modelo=True, ids=None):
    import sys
    (tmp_path / "scripts").mkdir()
    for f in ("validacao_v3.sh", "rollout_dt.py", "schedule.py"):
        shutil.copy(ROOT / "scripts" / f, tmp_path / "scripts")
    (tmp_path / "configs").mkdir()
    shutil.copy(ROOT / "configs/step_timing_v3.yaml", tmp_path / "configs")
    (tmp_path / "configs/split_v3.json").write_text(json.dumps({"test": ["t1"], "val": ["v1", "v2"]}))
    (tmp_path / "configs/val_v3_maquinas.json").write_text(json.dumps(ids or {"mint35": ["v1", "v2"]}))
    (tmp_path / ".venv/bin").mkdir(parents=True)
    (tmp_path / ".venv/bin/python").symlink_to(sys.executable)
    (tmp_path / "validacao_v3.modelos").write_text("l015 l0\n")
    for tag in (("l015", "l0") if com_modelo else ("l015",)):
        (tmp_path / f"dt_v3_{tag}").mkdir()
        (tmp_path / f"dt_v3_{tag}/model.pt").write_text("x")
        (tmp_path / f"dt_v3_{tag}/rtg.json").write_text(json.dumps({"p90": 0.2, "p95": 0.31}))
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "hostname").write_text(f"#!/bin/sh\necho {maquina_host}\n")
    (fake / "hostname").chmod(0o755)
    import os
    env = dict(os.environ, PATH=f"{fake}:{os.environ['PATH']}", PYTHONPATH=f"{tmp_path}:{ROOT}")
    return subprocess.run(["bash", "scripts/validacao_v3.sh", "--checar"], cwd=tmp_path,
                          capture_output=True, text=True, env=env)


def test_validacao_v3_checar_ok(tmp_path):
    out = _repo_v3(tmp_path)
    assert "máquina: mint35" in out.stdout and "2 cenários nesta máquina" in out.stdout
    assert "l0p95=dt_v3_l0/model.pt@0.31" in out.stdout and "l015p90=dt_v3_l015/model.pt@0.2" in out.stdout
    falhas = [l for l in out.stdout.splitlines() if l.startswith("FALHOU") and "snort" not in l]
    assert not falhas, out.stdout


def test_validacao_v3_recusa_teste_e_modelo_faltando(tmp_path):
    out = _repo_v3(tmp_path, com_modelo=False, ids={"mint35": ["v1", "t1"]})
    assert out.returncode == 1
    assert "faltam: dt_v3_l0(p90) dt_v3_l0(p95)" in out.stdout and "FALHOU  nenhum cenário de teste" in out.stdout
