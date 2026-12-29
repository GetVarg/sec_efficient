"""Divisão do que falta do ciclo entre máquinas (scripts/dividir_ciclo.py)."""
import json
import subprocess
import sys
from pathlib import Path

from scripts.dividir_ciclo import dividir, ler_feitos, ler_ids, ordem_ponderada

ROOT = Path(__file__).resolve().parents[1]


def _runs(sid, ad_reps, base=True):
    linhas = []
    if base:
        linhas += [f"runs_dt_cycle/w0/{sid}-00-nothing-r0/pronto",
                   f"runs_dt_cycle/w0/{sid}-A0-nothing-r0/pronto"]
    linhas += [f"runs_dt_cycle/w0/{sid}-AD-dt-r{r}/pronto" for r in ad_reps]
    return linhas


def test_ler_feitos_conta_reps_e_ignora_lixo():
    feitos = ler_feitos(_runs("aa11", [0, 1, 2, 3]) + ["lixo", "", "runs_dt_cycle/w0/.locks"])
    assert feitos["aa11"]["ad"] == {0, 1, 2, 3}
    assert feitos["aa11"]["outros"] == 2
    assert set(feitos) == {"aa11"}


def test_ordem_ponderada():
    assert ordem_ponderada({"a": 2, "b": 2, "c": 1}) == ["a", "b", "c", "a", "b"]


def test_dividir_pula_completos_retoma_no_dono_e_distribui_novos():
    feitos = {
        "book": ler_feitos(_runs("c1", [0, 1, 2, 3]) + _runs("p1", [0, 1])),
        "mint35": ler_feitos(_runs("c2", [0, 1, 2, 3]) + _runs("p2", [], base=True)),
    }
    ids = ["c1", "c2", "p1", "p2"] + [f"n{i}" for i in range(10)]
    atrib, resumo = dividir(ids, feitos, {"book": 2, "pc4": 2, "mint35": 1}, reps=4)
    assert resumo == {"total": 14, "completos": 2, "retomar": 2, "novos": 10}
    assert "p1" in atrib["book"] and "p2" in atrib["mint35"]
    todos = [s for lista in atrib.values() for s in lista]
    assert len(todos) == len(set(todos)) == 12          # nenhum cenário em duas máquinas
    assert not {"c1", "c2"} & set(todos)
    novos = {n: [s for s in l if s.startswith("n")] for n, l in atrib.items()}
    assert (len(novos["book"]), len(novos["pc4"]), len(novos["mint35"])) == (4, 4, 2)


def test_ler_ids_aceita_os_dois_formatos(tmp_path):
    a = tmp_path / "a.json"
    a.write_text(json.dumps({"test_ids": ["x"]}))
    b = tmp_path / "b.json"
    b.write_text(json.dumps({"train": ["y"], "val": [], "test": []}))
    assert ler_ids(a) == ["x"] and ler_ids(b) == ["y"]


def test_cli(tmp_path):
    ids = tmp_path / "ids.json"
    ids.write_text(json.dumps({"test_ids": ["c1", "n1", "n2", "n3"]}))
    book = tmp_path / "book.txt"
    book.write_text("\n".join(_runs("c1", [0, 1, 2, 3])))
    out = subprocess.run(
        [sys.executable, "scripts/dividir_ciclo.py", "--ids", str(ids), "--feitos", f"book={book}",
         "--pesos", "book=1", "pc4=1", "--saida", str(tmp_path / "s")],
        cwd=ROOT, capture_output=True, text=True, env={"PYTHONPATH": str(ROOT)},
    )
    assert out.returncode == 0, out.stderr
    b = json.loads((tmp_path / "s/ids_book.json").read_text())["test_ids"]
    p = json.loads((tmp_path / "s/ids_pc4.json").read_text())["test_ids"]
    assert sorted(b + p) == ["n1", "n2", "n3"]
