import json
import sys
from types import SimpleNamespace

import pytest

from coord_seg_sla.experiments.collector import calibrate_clean
from coord_seg_sla.experiments.scenarios import bank
from coord_seg_sla.experiments.policies import IDLE, MIX, Policy
from coord_seg_sla.core.types import Action

def test_bank_phase_variability():
    scenarios = list(bank())
    phases = [s["phases"] for s in scenarios]

    assert all(sum(p) == 15 for p in phases)
    assert all(p[2] >= 5 for p in phases)
    assert all(t % 2.5 == 0 for p in phases for t in p)

    assert len({p[0] for p in phases}) > 1
    assert len({p[1] for p in phases}) > 1

    assert scenarios == list(bank())

def test_phase_sampling():
    from random import Random
    from coord_seg_sla.experiments.scenarios import sample_phases

    plan = {
        "window_seconds": 2.5,
        "total_windows": 6,
        "min_windows": [1, 1, 2],
    }

    samples = [
        sample_phases(plan, Random(seed))
        for seed in range(100)
    ]

    # Horizonte constante
    assert all(sum(p) == 15 for p in samples)

    # Alinhamento com as janelas
    assert all(
        t % 2.5 == 0
        for p in samples
        for t in p
    )

    # Variabilidade temporal
    assert len({p[0] for p in samples}) > 1
    assert len({p[1] for p in samples}) > 1

    # Período mínimo de recuperação
    assert all(p[2] >= 5 for p in samples)

    # Reprodutibilidade
    assert (
        sample_phases(plan, Random(42))
        == sample_phases(plan, Random(42))
    )

def test_ataque_varia_por_cenario():
    tipos = {s["attack"]["type"] for s in bank()}
    assert len(tipos) >= 3  # o banco não é mais todo HTTP
    perfis = {s["attack"]["profile"] for s in bank()}
    assert perfis <= {"SC", "SV", "MC", "MV"}


def test_mix_soma_um():
    assert abs(sum(MIX.values()) - 1.0) < 1e-9


def test_unique_shapes_across_shards():
    scenarios = list(bank())
    shapes = {
        tuple(host["default_path_switch"] for host in scenario["topology"].values())
        for scenario in scenarios
    }
    assert len(shapes) == len(scenarios)
    assert len({s["id"] for s in scenarios}) == len(scenarios)


def test_clean_medians_by_group_and_shared_margins():
    scenario = dict(seed=1, id="pair", class_names={"b": "padrao", "a": "padrao"},
                    factor_ranges={"padrao": dict(factor_min=2, factor_max=2, tolerable_loss=0.02)})
    records = []
    for value in (9, 1, 3):
        rows = [[0.] * 29 for _ in range(4)]
        percentiles = {}
        for i, group in enumerate(sorted(scenario["class_names"])):
            rows[i][27] = value / 100
            percentiles[group] = {
                "latency_s": {"p95": value * (i + 1)},
                "jitter_s": {"p95": value / 10},
            }
        obs = SimpleNamespace(kpi=rows, sla=[[1, 0, 0, 0] for _ in range(4)],
                              sla_percentiles=percentiles)
        records.append(SimpleNamespace(observation=obs))
    calibrated = calibrate_clean(scenario, records)
    assert calibrated["id"] == scenario["id"]
    assert "classes" not in scenario
    assert calibrated["baselines"]["a"] == dict(latency_s=3, jitter_s=0.3, loss=0.03)
    assert calibrated["classes"]["b"]["tolerable_latency_s"] == 12
    assert records[0].observation.sla[0] == pytest.approx([1, -3, -0.3, -0.07])
    assert records[1].observation.sla[1] == pytest.approx([1, 10, 0.5, 0.01])
    assert records[0].observation.sla[2:] == [[1, 0, 0, 0], [1, 0, 0, 0]]


def test_mixture_changes_actions_within_episode():
    options = [IDLE, Action(0, "port_hopping"), Action(0, "replica_increase")]
    obs = SimpleNamespace(sla=[[0, 1, 1, 1]], entity_type=["HOST_GROUP"],
                          attack_detected=[1], mask=[1])
    def trajectory():
        policy = Policy("mixture", lambda: options, 123)
        return [policy.choose(obs) for _ in range(40)]
    actions = trajectory()
    assert actions == trajectory()
    assert set(actions) == set(options)


def test_rollback_after_intervention(monkeypatch):
    rollback = Action(None, "rollback")
    redirect = Action(0, "redirect:2")
    policy = Policy("mixture", lambda: [IDLE, redirect, rollback], 1)
    modes = iter(["rollback_aware", "capacity", "rollback_aware", "rollback_aware"])
    monkeypatch.setattr(policy.rng, "choices", lambda *a, **k: [next(modes)])
    obs = SimpleNamespace(sla=[[0, 1, 2, 3]], entity_type=["HOST_GROUP"],
                          attack_detected=[1], mask=[1])
    assert policy.choose(obs) == IDLE
    assert policy.choose(obs) == redirect
    obs.sla[0][2] -= 1
    assert policy.choose(obs) == rollback
    obs.sla[0][2] -= 1
    assert policy.choose(obs) == IDLE


def test_runner_publishes_and_resumes_triplets(tmp_path, monkeypatch):
    pytest.importorskip("fcntl")
    from coord_seg_sla.core.logging import digest
    from coord_seg_sla.core.types import Observation, StepRecord
    from coord_seg_sla.experiments.policies import IDLE
    from coord_seg_sla.metrics.report import records
    from scripts import run_simulation

    scenario = next(bank())
    groups = sorted(scenario["class_names"])
    order = []

    class ReplayEnv:
        def __init__(self, instance, spec, timing, cfg, stage, variant):
            order.append(variant)
            self.variant = variant
            self.spec = spec

        def reset(self, seed, realization=None):
            size = len(groups)
            self.obs = Observation([[0.001] * 29 for _ in groups], [[0] * 4 for _ in groups],
                                   [0] * size, ["HOST_GROUP"] * size, [1] * size, [],
                                   sla_percentiles={
                                       g: {"latency_s": {"p95": 0.001}, "jitter_s": {"p95": 0.001}}
                                       for g in groups
                                   })
            return self.obs

        def valid_actions(self):
            return [IDLE]

        def step(self, action):
            row = StepRecord(self.spec["id"], 0, self.spec["seed"], self.variant,
                             self.obs, action, "nada", 0, {}, 1, "teste", 0, 0, {}, [IDLE.catalog_entry()])
            return self.obs, 0, True, row

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "coord_seg_sla.net.smart_env_base", SimpleNamespace(SmartEnv=ReplayEnv))
    monkeypatch.setattr(run_simulation, "bank", lambda path: [scenario])
    monkeypatch.setattr(sys, "argv",
                        ["runner", "--cfg", "teste", "--output", str(tmp_path), "--repetitions", "1"])
    run_simulation.main()
    assert order == ["00", "A0", "AD"]
    manifests = [json.loads(p.read_text()) for p in tmp_path.glob("w*/*/pronto/manifest.json")]
    assert len(manifests) == 3
    assert {m["variant"] for m in manifests} == {"00", "A0", "AD"}
    assert all(m["scenario"] == manifests[0]["scenario"] for m in manifests)
    clean = next(tmp_path.glob("w*/*-00-*/pronto"))
    meta = json.loads((clean / "manifest.json").read_text())
    assert meta["sha256"] == digest(clean / "steps.csv")
    row = next(records(clean / "steps.csv"))
    assert meta["schema"] == 3 and row.reward is None
    assert row.valid_actions == [IDLE.catalog_entry()]
    assert "reward" not in (clean / "steps.csv").read_text().splitlines()[0].split(",")
    assert row.resources["policy_mode"] == "nothing"
    ad = next(records(next(tmp_path.glob("w*/*-AD-*/pronto")) / "steps.csv"))
    assert ad.resources["policy_mode"] in MIX                 # de onde veio a ação do AD
    limit = meta["scenario"]["classes"][groups[0]]["tolerable_latency_s"]
    assert row.observation.sla[0][1] == pytest.approx(limit - 0.001)
    run_simulation.main()
    assert order == ["00", "A0", "AD"]


def test_mixture_weights():
    assert MIX == {"random": .30, "rules": .25, "capacity": .25, "rollback_aware": .20}


def test_mixture_registra_o_modo_sorteado_sem_mudar_as_acoes(monkeypatch):
    options = [IDLE, Action(0, "port_hopping"), Action(0, "replica_increase")]
    obs = SimpleNamespace(sla=[[0, 1, 1, 1]], entity_type=["HOST_GROUP"], attack_detected=[1], mask=[1])
    policy = Policy("mixture", lambda: options, 123)
    modos = []
    for _ in range(200):
        policy.choose(obs)
        modos.append(policy.last_mode)
    assert set(modos) == set(MIX) and 0.2 < modos.count("random") / 200 < 0.4
    p2 = Policy("mixture", lambda: options, 1)
    monkeypatch.setattr(p2.rng, "choices", lambda *a, **k: ["rules"])
    assert p2.choose(obs) == Action(0, "port_hopping") and p2.last_mode == "rules"
