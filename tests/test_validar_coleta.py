"""Validação dos dados da coleta (scripts/validar_coleta.py)."""
import json

from scripts.validar_coleta import validar
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run


def test_completude_duplicata_e_split(tmp_path):
    a, b = tmp_path / "book" / "runs_v3" / "w0", tmp_path / "pc4" / "runs_v3" / "w0"
    for sid in ("s1", "s2"):
        _run(a, sid, "00", "nothing", LIMPO)
        _run(a, sid, "A0", "nothing", ATAQUE)
        for r in range(3 if sid == "s1" else 1):
            _run(a, sid, "AD", "mixture", ATAQUE, rep=r)
    _run(b, "s1", "00", "nothing", LIMPO)                    # duplicata em outra máquina
    split = tmp_path / "split.json"
    split.write_text(json.dumps(dict(train=["s1"], val=["s2"], test=["s3"])))
    out = validar([a.parent, b.parent], split, reps=3)
    assert "train             1 completos de 1" in out and "val               0 completos de 1 |   1 incompletos" in out
    assert "2. DUPLICATAS: 1" in out and "incompleto: s2 (val)" in out
