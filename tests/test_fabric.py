import sys
import pytest
from coord_seg_sla import ROOT
from coord_seg_sla.net.instance import Instance

pytestmark = pytest.mark.vm


@pytest.fixture
def fabric():
    if sys.platform != "linux":
        pytest.skip("Mininet requer Linux")
    pytest.importorskip("mininet")
    import os

    if os.geteuid():
        pytest.skip("Mininet requer root")
    from coord_seg_sla.net.smart_network.fabric import Fabric

    return lambda i: Fabric(
        Instance(i), ROOT / "configs/smart_topologies/hosts-toplogy-6hosts.json", 2
    )


def test_concurrent_instances(fabric):
    from concurrent.futures import ThreadPoolExecutor

    with fabric(0) as first:
        with fabric(1) as second, ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(net.sample, 1) for net in [first, second]]
            for job in jobs:
                assert all(x["latency_s"] > 0 for x in job.result().values())
        assert all(x["latency_s"] > 0 for x in first.sample(1).values())


def test_service_actions(fabric):
    with fabric(0) as net:
        group = next(iter(net.groups))
        svc = net.services[group]
        svc.apply("replica_expand")
        svc.apply("port_hopping")
        net.route(group, list(net.groups)[1])
        net.shape(group, 8.0)
        samples = net.sample(5)
        replicas = set().union(*(samples[h]["replies"] for h in net.groups[group]))
        assert len(replicas) >= 2
        svc.apply("replica_shrink")
        assert all(len(net.sample(0.5)[h]["replies"]) == 1 for h in net.groups[group])
