"""Diagnóstico das fontes de ruído entre gêmeos (scripts/diagnostico_ruido.py)."""
import csv
import json
import sys

from tests.test_recalcular_sla import ATAQUE, _run
from scripts.diagnostico_ruido import analisar, main


def _extras(pasta, vitimas, proc, maquina="BOOK"):
    arq = pasta / "steps.csv"
    linhas = list(csv.DictReader(arq.open()))
    for r, v, p in zip(linhas, vitimas, proc):
        r["ground_truth"] = json.dumps(dict(victim=v))
        r["processing_s"] = str(p)
        r["machine"] = maquina
        res = json.loads(r["resources"]); res["phase"] = "durante" if v else "antes"
        r["resources"] = json.dumps(res)
    with arq.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)


def _dados(raiz):
    for sid, alvo_ad in (("igual", ["a"]), ("diferente", ["b"])):
        a0 = _run(raiz, sid, "A0", "nothing", ATAQUE)
        _extras(a0, [[], ["a"], ["a"], []], [1.0, 1.2, 1.1, 1.0])
        ad = _run(raiz, sid, "AD", "dt", [(6, 0.05, 0.05, 0.0)] + ATAQUE[1:] if sid == "igual" else [(6, 0.05, 0.05, 0.0)] * 4)
        _extras(ad, [[], alvo_ad, alvo_ad, []], [1.0, 3.0, 1.1, 1.0])


def test_identifica_alvo_diferente_e_processamento(tmp_path):
    _dados(tmp_path / "w0")
    ps = {p["sid"]: p for p in analisar([tmp_path])}
    assert ps["igual"]["alvo_diferente"] is False and ps["diferente"]["janelas_alvo"] == 2
    assert abs(ps["igual"]["d"]) < 1e-12 and abs(ps["diferente"]["d"]) > 0
    assert ps["igual"]["dproc_total"] == 1.8 or abs(ps["igual"]["dproc_total"] - 1.8) < 1e-9


def test_relatorio(tmp_path, capsys):
    _dados(tmp_path / "w0")
    sys.argv = ["diagnostico_ruido.py", str(tmp_path)]
    main()
    out = capsys.readouterr().out
    assert "2 pares de gêmeos" in out and "alvo diferente em ≥1 janela" in out and "100.0% do ruído total" in out
    assert "durante" in out and "FASE" in out
