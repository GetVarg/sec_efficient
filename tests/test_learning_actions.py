from dataclasses import asdict
from types import SimpleNamespace

import pytest

from coord_seg_sla.learning.actions import KINDS, action_indices, feasible_actions, undo_depths


@pytest.fixture
def resources():
    return dict(replicas={"a": 1, "b": 3}, bandwidth_mbps={"a": 1, "b": 10},
                paths={"a": "b", "b": "a"})


def test_feasible_limits_and_history(resources):
    history = [(KINDS.index(k), None, None) for k in
               ("port_hopping", "NOTHING", "rollback", "NOTHING")]
    assert undo_depths(history) == [0, 1, 1, 0]
    options = feasible_actions(resources, 2, 1, ["a", "b"])
    decoded = {(KINDS[k], src, dst) for k, src, dst in options}
    assert decoded == {
        ("NOTHING", None, None), ("rollback", None, None),
        ("port_hopping", 0, None), ("port_hopping", 1, None),
        ("replica_increase", 0, None), ("replica_expand", 0, None),
        ("replica_decrease", 1, None), ("replica_shrink", 1, None),
        ("redirect", 0, 2), ("redirect", 1, 3),
        ("bw_increase", 2, None), ("bw_decrease", 3, None),
    }
    assert (KINDS.index("rollback"), None, None) not in feasible_actions(resources, 2, 0, ["a", "b"])


@pytest.mark.vm
@pytest.mark.parametrize("depth", [0, 1])
def test_catalog_matches_environment(resources, depth):
    from coord_seg_sla.net.smart_env_base import SmartEnv

    names = ["a", "b"]
    services = {g: SimpleNamespace(active=resources["replicas"][g], pool=range(3)) for g in names}
    net = SimpleNamespace(groups=names, services=services, paths=resources["paths"],
                          bandwidth=resources["bandwidth_mbps"])
    env = SimpleNamespace(fabric=net, undo_history=[None] * depth)
    expected = {action_indices(asdict(action), names) for action in SmartEnv.valid_actions(env)}
    assert set(feasible_actions(resources, 2, depth, names)) == expected
