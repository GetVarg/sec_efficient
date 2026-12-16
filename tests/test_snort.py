import os
from pathlib import Path
import shutil
import pytest
from coord_seg_sla import ROOT
from coord_seg_sla.detection.snort import Alert, alerts_to_host_flags, run_snort_on_pcap


@pytest.mark.parametrize("source", ["192.0.2.1", "192.0.2.2"])
def test_host_with_multiple_ips(source):
    mapping = {"192.0.2.1": "h1", "192.0.2.2": "h1", "192.0.2.3": "h2"}
    alerts = [Alert(source, "192.0.2.3", "teste", "0")]
    assert alerts_to_host_flags(alerts, mapping) == {"h1": 1, "h2": 0}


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
