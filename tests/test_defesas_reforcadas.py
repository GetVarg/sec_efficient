"""Defesas reforçadas (chave `defesas:`), sem subir a rede: o padrão não muda nada."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from coord_seg_sla.core.types import Action
from coord_seg_sla.net import defenses_remtd
from coord_seg_sla.net.defenses_remtd import Service
from coord_seg_sla.net.smart_env_graph import SmartEnvV2


def _env(tmp_path, monkeypatch, defesas=None):
    comandos = []
    monkeypatch.setattr(defenses_remtd, "of", lambda sw, cmd, arg: comandos.append((cmd, arg)))
    service = Service(0, "edge", ["b0", "b1", "b2"], [1, 2, 3])
    monkeypatch.setattr(service, "listen", Mock(return_value=[]))
    monkeypatch.setattr(service, "stop", Mock())
    bandwidth = {"l1": 10.0}
    net = SimpleNamespace(
        groups={"g": ["h1", "h2"]}, services={"g": service}, paths={"g": 0}, candidates={"g": [["x"], ["y"]]},
        clients={"h1": SimpleNamespace(IP=lambda: "10.0.0.1"), "h2": SimpleNamespace(IP=lambda: "10.0.0.2")},
        link_names=["l1"], base_bandwidth={"l1": 10.0}, bandwidth=bandwidth,
        shape=Mock(side_effect=bandwidth.__setitem__), route=Mock())
    if defesas is not None:
        net.defesas = defesas
    env = SmartEnvV2(None, {}, {}, None, tmp_path, "AD")
    env.fabric = net
    return env, service, bandwidth, comandos


def test_padrao_continua_como_sempre(tmp_path, monkeypatch):
    env, service, bandwidth, comandos = _env(tmp_path, monkeypatch)
    env.apply(Action(0, "port_hopping"))
    assert service.port == 8081 and not service.restrito          # reinicia na porta interna nova
    env.apply(Action(1, "bw_decrease"))
    assert bandwidth["l1"] == pytest.approx(9.7)                   # passo de 3%
    assert Action(1, "bw_increase") in env.valid_actions()
    env.apply(Action(1, "bw_increase"))
    assert Action(1, "bw_increase") not in env.valid_actions()     # teto = base


def test_port_hopping_remapear_so_clientes_passam_e_rollback_libera(tmp_path, monkeypatch):
    env, service, _, comandos = _env(tmp_path, monkeypatch, {"port_hopping": "remapear"})
    env.apply(Action(0, "port_hopping"))
    assert service.restrito and service.port == 8080               # não reinicia servidor
    fluxos = [a for c, a in comandos if c == "add-flow"]
    assert any("nw_src=10.0.0.1" in f and "priority=160" in f for f in fluxos)
    assert any("nw_src=10.0.0.2" in f for f in fluxos)
    assert any("priority=155" in f and f.endswith("actions=drop") for f in fluxos)
    env.apply(Action(None, "rollback"))
    assert not service.restrito and ("del-flows", f"cookie={service.cookie}/-1") in comandos


def test_banda_com_passo_e_teto_configuraveis(tmp_path, monkeypatch):
    env, _, bandwidth, _ = _env(tmp_path, monkeypatch, {"bw_passo": 0.25, "bw_teto": 1.5})
    env.apply(Action(1, "bw_decrease"))
    assert bandwidth["l1"] == pytest.approx(7.5)
    env.apply(Action(1, "bw_increase"))
    env.apply(Action(1, "bw_increase"))
    assert bandwidth["l1"] == pytest.approx(12.5)
    env.apply(Action(1, "bw_increase"))
    assert bandwidth["l1"] == pytest.approx(15.0) and Action(1, "bw_increase") not in env.valid_actions()
