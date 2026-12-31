"""Tráfego legítimo contínuo e ritmo fixo entre janelas (configs/step_timing_estavel.yaml)."""
import json
import sys
import types
from pathlib import Path

import pytest
import yaml

from coord_seg_sla import ROOT
from coord_seg_sla.net.instance import Instance


@pytest.fixture
def fabric_cls(monkeypatch, tmp_path):
    for name, attrs in {"mininet": {}, "mininet.net": {"Mininet": object},
                        "mininet.node": {"OVSSwitch": object}, "mininet.link": {"TCLink": object}}.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    monkeypatch.delitem(sys.modules, "coord_seg_sla.net.smart_network.fabric_base", raising=False)
    monkeypatch.setattr("coord_seg_sla.net.instance.ROOT", tmp_path)
    import coord_seg_sla.net.smart_network.fabric_base as fb
    monkeypatch.setattr(fb.time, "sleep", lambda s: None)
    return fb.Fabric


class Proc:
    def __init__(self, cmd, vivo=True):
        self.cmd, self.returncode, self.vivo, self.killed = cmd, (None if vivo else 1), vivo, False

    def poll(self):
        return self.returncode

    def kill(self):
        self.killed, self.returncode = True, -9

    def wait(self, timeout=None):     # processo que termina sozinho (ITGSend de uma janela)
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def communicate(self, timeout=None):
        self.returncode = 0
        return json.dumps(dict(latency_s=0.2, jitter_s=0.0, throughput_bps=0, loss=0.0,
                               replies={}, transactions=[])).encode(), None


class Host:
    def __init__(self, log, vivo=True):
        self.log, self.vivo = log, vivo

    def popen(self, cmd, **kw):
        p = Proc(list(cmd), self.vivo)
        self.log.append(p)
        return p


def _fabric(cls, vivo=True):
    chamadas = []
    f = cls.__new__(cls)
    f.instance = Instance(53)
    f.groups = {"g0": ["h1", "h2"], "g1": ["h3"]}
    f.services = {g: types.SimpleNamespace(vip=f"10.0.0.{i}") for i, g in enumerate(f.groups)}
    f.clients = {h: Host(chamadas, vivo) for h in ("h1", "h2", "h3")}
    f.receivers = []
    f.probe_mode = "spawn"
    return f, chamadas


def _itg(chamadas):
    return [p for p in chamadas if p.cmd[0] == "ITGSend"]


def test_trafego_por_janela_como_sempre(fabric_cls):
    f, ch = _fabric(fabric_cls)
    f.sample(2.5)
    f.sample(2.5)
    itg = _itg(ch)
    assert len(itg) == 4 and all(p.cmd[-1] == "2500" for p in itg)      # 2 grupos × 2 janelas


def test_trafego_continuo_abre_uma_vez_e_fecha_no_fim(fabric_cls):
    f, ch = _fabric(fabric_cls)
    f.traffic_mode = "continuous"
    for _ in range(3):
        amostra = f.sample(2.5)
        assert set(amostra) == {"h1", "h2", "h3"}
    itg = _itg(ch)
    assert len(itg) == 2 and all(p.cmd[-1] == "3600000" for p in itg)   # 1 por grupo, no episódio todo
    assert not any(p.killed for p in itg)                               # seguem vivos entre as janelas
    f._stop_continuous_traffic()
    assert all(p.killed for p in itg) and f._traffic is None


def test_trafego_continuo_que_morreu_vira_erro(fabric_cls):
    f, ch = _fabric(fabric_cls, vivo=False)
    f.traffic_mode = "continuous"
    with pytest.raises(RuntimeError, match="ITGSend contínuo parou"):
        f.sample(2.5)


def test_modo_de_trafego_invalido(fabric_cls):
    f, _ = _fabric(fabric_cls)
    f.traffic_mode = "outro"
    with pytest.raises(ValueError):
        f.sample(2.5)


def test_ritmo_fixo():
    from coord_seg_sla.net.smart_env_base import esperar_cadencia
    dormiu = []
    assert esperar_cadencia(100.0, 9.5, agora=lambda: 104.0, dormir=dormiu.append) == 0.0
    assert dormiu == [pytest.approx(5.5)]
    assert esperar_cadencia(100.0, 9.5, agora=lambda: 111.0, dormir=dormiu.append) == pytest.approx(1.5)
    assert len(dormiu) == 1                                              # atrasado: não dorme


def test_config_estavel():
    t = yaml.safe_load((ROOT / "configs/step_timing_estavel.yaml").read_text())
    assert t["probe_mode"] == "persistent" and t["traffic_mode"] == "continuous" and t["fixed_cadence"] is True
    assert t["capture_window_s"] == 2.5
    padrao = yaml.safe_load((ROOT / "configs/step_timing.yaml").read_text())
    assert not {"probe_mode", "traffic_mode", "fixed_cadence"} & set(padrao)   # o padrão não muda
