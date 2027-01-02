"""Carga da CPU por tipo de ataque (scripts/carga_por_ataque.py), sem rede."""
import csv
import json

from scripts.carga_por_ataque import spearman, tabela
from tests.test_recalcular_sla import ATAQUE, LIMPO, _run


def _carga(pasta, valor, fases=("antes", "durante", "depois", "depois")):
    f = pasta / "steps.csv"
    linhas = list(csv.DictReader(f.open()))
    for r, fase in zip(linhas, fases):
        res = json.loads(r["resources"])
        res.update(load1=valor, cpus=4, phase=fase)
        r["resources"] = json.dumps(res)
    with f.open("w", newline="") as s:
        w = csv.DictWriter(s, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)


def test_aumento_de_carga_do_a0_sobre_o_00(tmp_path):
    a = tmp_path / "runs_v3" / "w0"
    _carga(_run(a, "s1", "00", "nothing", LIMPO), 1.0)
    _carga(_run(a, "s1", "A0", "nothing", ATAQUE), 3.0)
    texto = tabela([a.parent])
    assert "1 cenários" in texto and "+0.500" in texto


def test_spearman():
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == -1.0
