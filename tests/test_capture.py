import shutil
import sys
import pytest
from coord_seg_sla import ROOT
from coord_seg_sla.net.instance import Instance


@pytest.mark.vm
def test_capture_kpis(tmp_path):
    if sys.platform != "linux":
        pytest.skip("Linux necessário")
    import os

    if not shutil.which("dumpcap") or os.geteuid():
        pytest.skip("dumpcap e privilégios necessários")
    from coord_seg_sla.net.smart_network.fabric import Fabric
    from coord_seg_sla.net.smart_network.capture import capture
    from coord_seg_sla.net.smart_network.kpis import read_kpis

    with Fabric(
        Instance(0), ROOT / "configs/smart_topologies/hosts-toplogy-6hosts.json", 0
    ) as net:
        edge, client = tmp_path / "edge.pcapng", tmp_path / "client.pcapng"
        with (
            capture(edge, [net.links[net.edge, p].name for p in net.transit.values()]),
            capture(
                client,
                [
                    net.links[net.access[g], net.clients[h]].name
                    for g, hosts in net.groups.items()
                    for h in hosts
                ],
            ),
        ):
            net.sample(1.0)
        metrics = read_kpis(edge, client, net.endpoints(), 1.0)
        assert all(
            m["throughput_bps"] > 1 and m["latency_s"] < 30 for m in metrics.values()
        )
