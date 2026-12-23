from dataclasses import asdict
from types import SimpleNamespace
import pytest
from coord_seg_sla.core.sla import load_classes, excess
from coord_seg_sla.core.observation_base import observe
from coord_seg_sla.core.logging import atomic_folder
from coord_seg_sla.core.seeding import derive_seed
from coord_seg_sla.detection.snort import Alert, alerts_to_host_flags
from coord_seg_sla.metrics.metrics import (
    violations,
    detection,
    containment,
    cost,
    paired_areas,
)
from coord_seg_sla.experiments.scenarios import bank, windows
from scripts.run_calibration_step import evaluate


@pytest.mark.parametrize("size", [3, 5, 10])
def test_shapes_and_private_labels(size):
    groups = {f"s{i}": [f"h{i}"] for i in range(size)}
    samples = {
        h[0]: dict(latency_s=0.002, jitter_s=0.001, throughput_bps=3000,
                   probe={"transactions": [[0, 0.001], [1, 0.003]]})
        for h in groups.values()
    }
    state = dict(
        groups=groups,
        samples=samples,
        flags={h: 0 for h in samples},
        assignments={
            g: {"sla_class": "padrao", "tolerable_latency_s": 0.006,
                "tolerable_jitter_s": 0.006, "tolerable_loss": 0.01}
            for g in groups
        },
        bandwidth={g: 10 for g in groups},
        paths={g: g for g in groups},
    )
    recorded = dict(state=state, ground_truth={"attackers": ["h0"]})
    obs = observe(**recorded["state"])
    recorded["ground_truth"]["attackers"] = ["h1"]
    assert observe(**recorded["state"]) == obs
    assert len(obs.kpi) == len(obs.mask) == 2 * size
    assert all(len(row) == 29 for row in obs.kpi)
    assert all(len(row) == 4 for row in obs.sla)
    assert "ground_truth" not in asdict(obs)


def test_sla_relativa_ao_tamanho_da_rede():
    import random
    from coord_seg_sla.experiments.scenarios import thresholds_for

    ranges = {"critico": {"factor_min": 1.0, "factor_max": 1.0, "tolerable_loss": 0.005}}
    pequena = thresholds_for("critico", {"latency_s": 0.001, "jitter_s": 0.0005},
                             ranges, random.Random(0))
    grande = thresholds_for("critico", {"latency_s": 0.010, "jitter_s": 0.0005},
                            ranges, random.Random(0))
    # latência/jitter escalam com a base da topologia; a perda é piso absoluto
    assert grande["tolerable_latency_s"] == pytest.approx(10 * pequena["tolerable_latency_s"])
    assert pequena["tolerable_loss"] == grande["tolerable_loss"] == 0.005
    assert pequena["sla_class"] == "critico"


def test_violation():
    assert excess(0, 0) == 0
    assert excess(1e-8, 0) == 1
    assert excess(0.0003, 0.0002) == pytest.approx(0.5)
    result = violations([0, 1, 2, 0, 1, 0, 0], [2] * 7, 4)
    assert result == dict(P=2, A=8, D=6, N=2, L=4, TTR=[8, 2], compliance=1 - 6 / 14)
    assert violations([1], [2], 4)["TTR"] == [None]
    assert paired_areas([2, 0], [1, 3], [2, 4]) == dict(A_ind=2, A_evit=12)


def test_detection_cost_containment():
    assert detection([1, 0, 1, 0], [0, 1, 1, 0], [2] * 4) == dict(
        tp=1, fp=1, tn=1, fn=1, delay_s=[2]
    )
    alert = Alert("192.0.2.1", "192.0.2.2", "1:1000001:1", "now")
    assert alerts_to_host_flags([alert], {"192.0.2.1": "h1", "192.0.2.2": "h2"}) == {
        "h1": 1,
        "h2": 0,
    }
    row = SimpleNamespace(
        variant="AD",
        action_class="contencao",
        duration_s=2,
        resources=dict(effective=False, bandwidth_mbps={"g": 5}, replicas={"g": 3}),
        ground_truth={"attacker_metrics": {"h": {"delivered_packets": 4}}},
    )
    assert containment([row]) == 4
    assert cost([row]) == dict(
        mbps_seconds=10,
        replica_seconds=6,
        classes={"contencao": 1},
        ineffective=1,
    )


def test_atomic(tmp_path):
    out = tmp_path / "pronto"
    with pytest.raises(RuntimeError), atomic_folder(out) as stage:
        (stage / "steps.csv").write_text("partial")
        raise RuntimeError("interrompido")
    assert not out.exists()
    with atomic_folder(out) as stage:
        (stage / "steps.csv").write_text("ok")
    assert (out / "steps.csv").read_text() == "ok"
    with pytest.raises(FileExistsError), atomic_folder(out):
        pass


def test_scenarios():
    scenarios = list(bank())
    assert scenarios == list(bank())
    assert all(200000 <= s["seed"] <= 200999 for s in scenarios)
    assert derive_seed("a", 1) != derive_seed("a1")
    assert list(windows([2, 6, 1], 5)) == [
        ("antes", 2),
        ("durante", 5),
        ("durante", 1),
        ("depois", 1),
    ]
    assert all(row[1:] == (None, None, None, None) for row in evaluate([]))


def test_smart_actions():
    from coord_seg_sla.net.smart_actions import translate
    from coord_seg_sla.core.types import Action

    groups = {"s101": ["h1"], "s102": ["h2"]}
    links = [("s101", "s0"), ("s102", "s0")]
    assert translate("bw:s0:s102:1", groups, links) == Action(3, "bw_increase")
    assert translate("redirect:h2:through:s101", groups, links) == Action(
        1, "redirect:s101"
    )
    assert translate("NO_ACTION", groups, links) == Action(None, "NOTHING")
