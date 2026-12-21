import json
import os
import shutil
from pathlib import Path

import pytest

from coord_seg_sla import ROOT
from coord_seg_sla.metrics.report import records


def test_recorded_identity_is_private(tmp_path):
    cfg = Path(os.environ.get("SNORT_CONFIG", "/usr/local/etc/snort/snort.lua"))
    if not cfg.is_file() or not shutil.which("snort"):
        pytest.skip("Requer Snort 3")
    pytest.importorskip("scapy")
    from coord_seg_sla.experiments.recorded import import_episode

    pcap = str(ROOT / "tests/data/icmp-limiar.pcap")
    endpoints = {"h1": ["192.0.2.1", "192.0.2.10"], "h2": ["192.0.2.2", "192.0.2.11"]}
    groups = {"s101": ["h1"], "s102": ["h2"]}
    step = dict(
        duration_s=5,
        edge_pcap=pcap,
        client_pcap=pcap,
        action="NOTHING",
        resources=dict(
            replicas={g: 1 for g in groups},
            bandwidth_mbps={g: 10 for g in groups},
            paths={g: g for g in groups},
            effective=True,
        ),
    )
    desc = dict(
        scenario=dict(id="rotulo", seed=200000, classes={g: "padrao" for g in groups}),
        groups=groups,
        endpoints=endpoints,
        machine="fixture",
        worker=0,
        variant="A0",
        policy="nothing",
        repetition=0,
        timing={"capture_window_s": 5},
        commit=None,
        steps=[step],
    )
    path = tmp_path / "episode.json"
    measurements = []
    for host in endpoints:
        step["ground_truth"] = dict(
            attackers=[host],
            attack_type="exemplo",
            victim="s102",
            delivered_packets={host: 0},
        )
        path.write_text(json.dumps(desc))
        destination = tmp_path / host
        import_episode(path, cfg, destination)
        measurements.append(next(records(destination / "pronto" / "steps.csv")))
    a, b = measurements
    assert a.observation == b.observation
    assert a.observation.attack_detected == [1, 0, 1, 0]
    for group in groups:
        for metric in ("latency_s", "jitter_s"):
            stats = a.observation.sla_percentiles[group][metric]
            assert stats["n"] == 0
            assert stats["p95"] is None
    assert a.ground_truth["source_groups"] != b.ground_truth["source_groups"]
