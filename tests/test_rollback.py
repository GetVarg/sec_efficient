from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coord_seg_sla.core.types import Action
from coord_seg_sla.experiments.policies import IDLE
from coord_seg_sla.net.defenses_remtd import Service
from coord_seg_sla.net.smart_env_base import SmartEnv


def test_progressive_rollback(tmp_path, monkeypatch):
    # Exercita o catálogo e os métodos reais de serviço sem subir a rede.
    service = Service(0, None, ["a", "b"], [1, 2])
    monkeypatch.setattr(service, "configure", Mock())
    monkeypatch.setattr(service, "listen", Mock(return_value=[]))
    paths = {"s1": "s1", "s2": "s2"}
    bandwidth = {"s1": 1.1, "s2": 10.0}
    net = SimpleNamespace(groups=paths.copy(), services=dict.fromkeys(paths, service),
                          paths=paths, bandwidth=bandwidth, route=paths.__setitem__,
                          shape=Mock(side_effect=bandwidth.__setitem__))
    env = SmartEnv(None, {}, {}, None, tmp_path, "AD")
    env.fabric = net
    rollback = Action(None, "rollback")
    assert rollback not in env.valid_actions()
    env.apply(Action(0, "replica_expand"))
    env.apply(Action(0, "port_hopping"))
    env.apply(Action(0, "redirect:s2"))
    env.apply(Action(2, "bw_decrease"))
    env.apply(IDLE)
    assert (service.active, service.port, paths["s1"], bandwidth["s1"]) == (2, 8081, "s2", 1)
    assert rollback in env.valid_actions()

    # Uma falha de restauração preserva a entrada para a próxima tentativa.
    net.shape.side_effect = RuntimeError("falha")
    with pytest.raises(RuntimeError):
        env.apply(rollback)
    assert rollback in env.valid_actions()
    net.shape.side_effect = bandwidth.__setitem__
    assert env.apply(rollback) == pytest.approx(0.1)
    assert bandwidth["s1"] == 1.1
    env.apply(rollback)
    assert paths["s1"] == "s1"
    env.apply(rollback)
    assert service.port == 8080 and service.active == 2
    env.apply(rollback)
    assert service.active == 1
    with pytest.raises(ValueError):
        env.apply(rollback)
