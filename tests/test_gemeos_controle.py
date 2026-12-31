"""Gêmeos de controle na coleta (scripts/run_simulation.py)."""
import sys

from coord_seg_sla import ROOT
from coord_seg_sla.experiments.scenarios import bank
from scripts.run_simulation import is_controle


def test_sorteio_pelo_id_e_reprodutivel_e_perto_de_5_porcento():
    ids = [s["id"] for _, s in zip(range(500), bank(ROOT / "configs/scenarios_v2.yaml"))]
    escolhidos = [i for i in ids if is_controle(i, 0.05)]
    assert 10 <= len(escolhidos) <= 45                       # ~25 de 500
    assert escolhidos == [i for i in ids if is_controle(i, 0.05)]   # mesmo sorteio sempre
    assert not any(is_controle(i, 0.0) for i in ids)


def test_run_simulation_roda_os_gemeos_so_nos_sorteados(tmp_path, monkeypatch):
    import scripts.run_simulation as rs
    chamadas = []
    monkeypatch.setattr(rs, "clean_reference",
                        lambda raiz, inst, s, t, cfg, rep: (chamadas.append(("00", raiz.name, s["id"])), (raiz, s))[1])
    monkeypatch.setattr(rs, "collect",
                        lambda raiz, inst, s, t, cfg, nome, rep, attack: chamadas.append((nome, raiz.name, s["id"])))
    cenarios = list(bank(ROOT / "configs/scenarios_v2.yaml"))
    alvo = next(i for i, s in enumerate(cenarios) if is_controle(s["id"], 0.05))
    outro = next(i for i, s in enumerate(cenarios) if not is_controle(s["id"], 0.05))
    for indice, espera_gemeos in ((alvo, True), (outro, False)):
        chamadas.clear()
        monkeypatch.setattr(sys, "argv", ["run_simulation", "--cfg", "x", "--scenarios", str(ROOT / "configs/scenarios_v2.yaml"),
                                          "--output", str(tmp_path / "runs_v3"), "--worker-global-id", str(indice),
                                          "--num-workers-global", str(len(cenarios)), "--repetitions", "3",
                                          "--gemeos-frac", "0.05"])
        rs.main()
        gemeos = [c for c in chamadas if c[1] == "runs_v3_gemeos"]
        principais = [c for c in chamadas if c[1] == "runs_v3"]
        assert len(principais) == 5                          # 00, A0 e 3 AD
        assert (gemeos == [("00", "runs_v3_gemeos", cenarios[indice]["id"]),
                           ("nothing", "runs_v3_gemeos", cenarios[indice]["id"])]) is espera_gemeos
        assert espera_gemeos or not gemeos
