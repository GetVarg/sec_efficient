import os
from pathlib import Path
import shutil
import pytest
from coord_seg_sla import ROOT
from coord_seg_sla.detection.snort import run_snort_on_pcap


def test_json_alerts(tmp_path):
    cfg = Path(os.environ.get("SNORT_CONFIG", "/usr/local/etc/snort/snort.lua"))
    if not cfg.is_file() or not shutil.which("snort"):
        pytest.skip("Requer instalação do Snort 3")
    raw = tmp_path / "alerts.jsonl"
    alerts = run_snort_on_pcap(ROOT / "tests/data/icmp-limiar.pcap", cfg, raw)
    assert alerts and all(
        a.src_addr == "192.0.2.1" and a.rule == "1:1000001:1" for a in alerts
    )
    assert len(raw.read_text().splitlines()) == len(alerts)
