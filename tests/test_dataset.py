import json
import pytest
from coord_seg_sla.core.logging import write_steps, digest
from coord_seg_sla.core.types import Action, Observation, StepRecord
from coord_seg_sla.metrics.report import records, report
from coord_seg_sla.experiments.variants import compare
from scripts.merge_dataset import merge


def make_run(folder, variant):
    folder.mkdir(parents=True)
    scenario = dict(id="t1", seed=200000, classes={"s1": {
        "sla_class": "padrao", "tolerable_latency_s": 0.006,
        "tolerable_jitter_s": 0.006, "tolerable_loss": 0.01}})
    meta = dict(
        run="t1-" + variant,
        scenario=scenario,
        machine="m1",
        worker=0,
        repetition=0,
        variant=variant,
    )
    obs = Observation(
        [[0.012] * 29], [[1, -0.006, -0.006, 0.0]], [0], ["HOST_GROUP"], [1], []
    )
    r = StepRecord(
        "t1",
        0,
        200000,
        variant,
        obs,
        Action(None, "NOTHING"),
        "nada",
        0,
        {"victim": "s1", "attacker_metrics": {}},
        2,
        "m1",
        0,
        0,
        dict(replicas={"s1": 1}, bandwidth_mbps={"s1": 10}, effective=False),
    )
    write_steps(folder / "steps.csv", [r])
    meta["sha256"] = digest(folder / "steps.csv")
    (folder / "manifest.json").write_text(json.dumps(meta))
    return meta


def test_merge_and_pair(tmp_path):
    runs = tmp_path / "runs"
    pairs = []
    for variant in ("AD", "A0", "00", "0D"):
        folder = runs / variant / "pronto"
        meta = make_run(folder, variant)
        rows = list(records(folder / "steps.csv"))
        pairs.append((meta, rows))
        summary = report(folder, 2)
        assert summary["groups"]["s1"]["violation"]["A"] == 2
        assert summary["classes"]["padrao"]["D"] == 2
    assert all(r["A_ind"] == r["A_evit"] == 0 for r in compare(pairs))
    with pytest.raises(ValueError):
        compare(pairs[:-1])
    assert merge([runs], tmp_path / "dataset", ["t1", "t2"]) == ["t2"]
    assert len((tmp_path / "dataset/dataset.csv").read_text().splitlines()) == 5
    (runs / "AD/pronto/steps.csv").write_text("corrompido")
    with pytest.raises(ValueError):
        merge([runs], tmp_path / "inválido", ["t1"])
    assert not (tmp_path / "inválido").exists()
