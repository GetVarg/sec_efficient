"""Piso de ruído (scripts/ruido.py): separa runs parados (= A0 de novo) dos que agiram."""
import csv
import json
import sys

from tests.test_selecionar_melhores_reps import _run
from scripts.ruido import carregar_runs, main


def _com_acoes(pasta, tipos):
    """Reescreve as ações do steps.csv de um run (linhas 1..N-1)."""
    arq = pasta / "steps.csv"
    linhas = list(csv.DictReader(arq.open(encoding="utf8")))
    for linha, tipo in zip(linhas[1:], tipos):
        linha["action"] = json.dumps(dict(action_type=tipo, entity_index=0))
    with arq.open("w", newline="", encoding="utf8") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)


def _cenario(raiz):
    _run(raiz, "s1", "A0", [0, 3, 3, 3], "nothing")
    _run(raiz, "s1", "AD", [0, 3, 3, 3], "dt", rep=0)                       # parado, mesma realização
    _run(raiz, "s1", "AD", [0, 2, 3, 3], "dt", rep=1)                       # parado, outra realização
    _com_acoes(_run(raiz, "s1", "AD", [0, 1, 1, 1], "dt", rep=2), ["port_hopping:x", "NOTHING", "NOTHING"])


def test_classifica_parados_e_acoes(tmp_path):
    _cenario(tmp_path / "w0")
    runs = {r["rep"]: r for r in carregar_runs([tmp_path])}
    assert runs[0]["n_qualquer"] == 0 and runs[0]["dsla"] == 0 and runs[0]["rho"] == 0
    assert runs[1]["n_qualquer"] == 0 and runs[1]["dsla"] > 0
    assert runs[2]["n_qualquer"] == 1 and runs[2]["rho"] > 0


def test_relatorio(tmp_path, capsys):
    _cenario(tmp_path / "w0")
    sys.argv = ["ruido.py", str(tmp_path)]
    main()
    out = capsys.readouterr().out
    assert "mesma realização do A0 (rep 0)" in out and "1 ação" in out and "LEITURA" in out


def test_min_sinal_mostra_parados_no_subconjunto(tmp_path, capsys):
    raiz = tmp_path / "w0"
    _run(raiz, "s1", "00", [0, 0, 0, 0], "nothing")
    _cenario(raiz)
    sys.argv = ["ruido.py", str(tmp_path), "--min-sinal", "0.1"]
    main()
    out = capsys.readouterr().out
    assert "runs SEM AÇÃO nesses cenários" in out and "runs COM ação [dt]" in out
