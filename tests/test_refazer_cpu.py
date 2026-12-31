"""Refazer runs com a CPU estourada (scripts/run_simulation.py)."""
import csv
import json

from scripts.run_simulation import com_cpu_ok, esperar_carga, sobrecarga


def _run(raiz, nome, cargas, cpus=4):
    p = raiz / "w0" / nome / "pronto"
    p.mkdir(parents=True)
    with (p / "steps.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["step", "resources"])
        w.writeheader()
        for i, c in enumerate(cargas):
            w.writerow(dict(step=i, resources=json.dumps(dict(load1=c, cpus=cpus))))
    return p


def test_sobrecarga(tmp_path):
    assert sobrecarga(_run(tmp_path, "a", [2, 5, 6, 3])) == 0.5
    assert sobrecarga(tmp_path / "nao_existe") is None


def test_refaz_ate_o_limite_e_guarda_o_descartado(tmp_path):
    raiz = tmp_path / "runs_v3"
    seq = iter([[5, 5, 5, 1], [1, 1, 1, 1]])                  # 1ª estourada, 2ª limpa
    chamadas, logs = [], []

    def executar():
        chamadas.append(1)
        return _run(raiz, "s1-A0-nothing-r0", next(seq))

    out = com_cpu_ok(executar, raiz, 0.2, 1, log=lambda *a, **k: logs.append(a), esperar=lambda: None)
    assert len(chamadas) == 2 and sobrecarga(out) == 0.0
    assert (tmp_path / "runs_v3_descartados_cpu" / "s1-A0-nothing-r0-t0" / "pronto" / "steps.csv").exists()
    assert json.loads((out.parent / "refeito_cpu.json").read_text())["tentativas"] == 2 and logs


def test_nao_refaz_sem_registro_nem_alem_do_maximo(tmp_path):
    raiz = tmp_path / "runs_v3"
    n = []
    out = com_cpu_ok(lambda: n.append(1) or _run(raiz, f"x{len(n)}", [9, 9]), raiz, 0.2, 0,
                     log=lambda *a, **k: None, esperar=lambda: None)
    assert len(n) == 1 and sobrecarga(out) == 1.0                # máximo 0: desligado, fica como está
    out = com_cpu_ok(lambda: n.append(1) or _run(raiz, f"y{len(n)}", [9, 9]), raiz, 0.2, 1,
                     log=lambda *a, **k: None, esperar=lambda: None)
    assert len(n) == 3 and sobrecarga(out) == 1.0                # refez 1 vez e ficou com a última
    pasta = raiz / "w0" / "velho" / "pronto"
    pasta.mkdir(parents=True)
    (pasta / "steps.csv").write_text("step,resources\n0,{}\n")
    assert com_cpu_ok(lambda: pasta, raiz, 0.2, 3, esperar=lambda: None) == pasta   # run antigo, sem carga


def test_tupla_do_clean_reference(tmp_path):
    raiz = tmp_path / "runs_v3"
    seq = iter([[9, 9], [1, 1]])
    out = com_cpu_ok(lambda: (_run(raiz, "s1-00-nothing-r0", next(seq)), {"cal": 1}), raiz, 0.2, 1,
                     log=lambda *a, **k: None, esperar=lambda: None)
    assert out[1] == {"cal": 1} and sobrecarga(out[0]) == 0.0


def test_esperar_carga_para_quando_baixa():
    cargas = iter([10, 9, 2])
    dormiu = []
    esperar_carga(frac=0.8, max_s=60, dormir=dormiu.append, carga=lambda: next(cargas), nucleos=4)
    assert dormiu == [5, 5]
