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
    from coord_seg_sla.net.smart_network.fabric_base import Fabric
    from coord_seg_sla.net.smart_network.capture import capture
    from coord_seg_sla.net.smart_network.kpis import read_kpis

    with Fabric(
        Instance(0), ROOT / "configs/smart_topologies/hosts-toplogy-6hosts.json", 0
    ) as net:
        edge, client = tmp_path / "edge.pcapng", tmp_path / "client.pcapng"
        edge_ports = [net.links[net.edge, p].name for p in net.transit.values()]
        access_ports = [
            net.links[net.access[g], net.clients[h]].name
            for g, hosts in net.groups.items()
            for h in hosts
        ]
        with capture(edge, edge_ports), capture(client, access_ports):
            probes = net.sample(1.0)
        metrics = read_kpis(edge, client, net.endpoints(), 1.0)
        # vazão: do pcap (fluxo D-ITG real)
        assert all(m["throughput_bps"] > 1 for m in metrics.values())
        # latência do SLA: da sonda, que é o que o ambiente passa a usar
        assert all(p["latency_s"] < 30 for p in probes.values())
