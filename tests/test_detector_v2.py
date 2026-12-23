import csv
import json
from types import SimpleNamespace

from coord_seg_sla.detection.snort import Alert, GRAPH_DETECTOR
from coord_seg_sla.net.smart_env_graph import SmartEnvV2
from scripts.detector_v2 import characterize


def test_flags_depend_on_alert_endpoints():
    net = SimpleNamespace(groups={"a": ["h1"], "b": ["h2"]},
                          services={"a": SimpleNamespace(vip="v1"), "b": SimpleNamespace(vip="v2")},
                          clients={"h1": SimpleNamespace(IP=lambda: "c1"),
                                   "h2": SimpleNamespace(IP=lambda: "c2")})
    for source, dest, expected in [("c1", "v2", [1, 1]), ("unknown", "v2", [0, 1]),
                                   ("unknown", "unknown", [0, 0]), ("c1", "unknown", [1, 0])]:
        flags = SmartEnvV2.host_flags(None, net, [Alert(source, dest, "", "")])
        assert [flags["h1"], flags["h2"]] == expected


def test_confusion_matrix_and_missing_raw(tmp_path):
    root = tmp_path / "pronto"
    root.mkdir()
    scenario = {"schema": 2, "id": "s", "classes": {"a": {}, "b": {}},
                "topology": {"h1": {"ip": "c1", "default_path_switch": "a"},
                             "h2": {"ip": "c2", "default_path_switch": "b"}}}
    meta = {"scenario": scenario}
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps(meta))
    with (root / "steps.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, ["step", "observation", "ground_truth", "resources"])
        writer.writeheader()
        for i, (victim, detected) in enumerate([("a", [0, 1]), ("b", [0, 1]), ("a", [0, 0])]):
            writer.writerow(dict(step=i, observation=json.dumps({
                "attack_detected": detected + [1], "entity_type": ["HOST_GROUP", "HOST_GROUP", "LINK"]}),
                ground_truth=json.dumps({"victim": [victim]}), resources='{"phase":"durante"}'))
    for i in (0, 1):
        (root / f"{i}.alerts.jsonl").write_text(json.dumps({
            "src_addr": "external", "dst_addr": "10.254.0.2", "rule": "r", "timestamp": "t"}))
    counts = characterize(tmp_path)
    assert [counts[k] for k in ("TP", "FP", "FN", "TN")] == [1, 1, 1, 1]
    assert counts["sem_alertas_brutos_disponiveis"] == 1
    (root / "2.alerts.jsonl").write_text("")
    replay = characterize(tmp_path)
    meta["detector"] = GRAPH_DETECTOR
    manifest.write_text(json.dumps(meta))
    recorded = characterize(tmp_path)
    for counts in (replay, recorded):
        assert [counts[k] for k in ("TP", "FP", "FN", "TN")] == [1, 1, 2, 2]
        assert counts["todas_vitimas_detectadas"] == 1
