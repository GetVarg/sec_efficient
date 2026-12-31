"""Sonda contínua (probe_mode: persistent): recorte por janela e o ciclo de vida real dos processos."""
import json
import subprocess
import sys
import threading
import time

import pytest

from coord_seg_sla.net.probe import Handler, LimitedThreadingTCPServer, ler_log, pendentes, resumir_janela
import types

from coord_seg_sla.net.instance import Instance


@pytest.fixture
def fabric_cls(monkeypatch, tmp_path):
    """Classe Fabric importável sem Mininet (só a lógica da sonda é exercitada)."""
    for name, attrs in {"mininet": {}, "mininet.net": {"Mininet": object},
                        "mininet.node": {"OVSSwitch": object}, "mininet.link": {"TCLink": object}}.items():
        monkeypatch.setitem(sys.modules, name, types.SimpleNamespace(**attrs))
    monkeypatch.delitem(sys.modules, "coord_seg_sla.net.smart_network.fabric_base", raising=False)
    monkeypatch.setattr("coord_seg_sla.net.instance.ROOT", tmp_path)
    from coord_seg_sla.net.smart_network.fabric_base import Fabric
    return Fabric


def _log(*eventos):
    return "".join(json.dumps(e) + "\n" for e in eventos)


def test_resumir_janela_usa_so_os_pedidos_comecados_na_janela():
    texto = _log(
        {"ev": "ready", "t": 0.0},
        {"ev": "start", "id": 1, "t": 0.5}, {"ev": "end", "id": 1, "t": 0.9, "ok": True, "delay": 0.4, "bytes": 3, "backend": "s0"},
        {"ev": "start", "id": 2, "t": 10.1}, {"ev": "end", "id": 2, "t": 10.4, "ok": True, "delay": 0.3, "bytes": 3, "backend": "s0"},
        {"ev": "start", "id": 3, "t": 10.8}, {"ev": "end", "id": 3, "t": 12.8, "ok": False, "delay": 2.0, "bytes": 0, "backend": None},
        {"ev": "start", "id": 4, "t": 11.5}, {"ev": "end", "id": 4, "t": 11.7, "ok": True, "delay": 0.2, "bytes": 3, "backend": "s1"},
        {"ev": "start", "id": 5, "t": 12.6},
    ) + '{"ev": "end", "id": 5'            # última linha pela metade: ignorada
    ini, fim = ler_log(texto)
    assert pendentes(ini, fim, 10.0, 12.5) == [] and pendentes(ini, fim, 12.5, 15.0) == [5]
    r = resumir_janela(ini, fim, 10.0, 12.5, 2.5)
    assert r["latency_s"] == pytest.approx(0.25) and r["jitter_s"] == pytest.approx(0.1)
    assert r["loss"] == pytest.approx(1 / 3) and r["replies"] == {"s0": 1, "s1": 1}
    assert [d for _, d in r["transactions"]] == [0.3, 0.2]


def test_janela_sem_resposta_igual_a_sonda_por_janela():
    r = resumir_janela({}, {}, 0.0, 2.5, 2.5)
    assert r["latency_s"] == 2.0 and r["loss"] == 0.0 and r["transactions"] == []


@pytest.fixture
def servidor():
    srv = LimitedThreadingTCPServer(("127.0.0.1", 0), Handler)
    srv.server_name = "backend0"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def test_sonda_continua_de_verdade(fabric_cls, servidor):
    reais = []

    class Host:
        def popen(self, cmd, **kw):     # roda a sonda de verdade, apontada ao servidor local
            p = subprocess.Popen(list(cmd) + [str(servidor)], **kw)
            reais.append(p)
            return p

    grupo = "g0"
    fabric = fabric_cls.__new__(fabric_cls)
    fabric.instance = Instance(51)
    fabric.groups = {grupo: ["h1", "h2"]}
    fabric.services = {grupo: types.SimpleNamespace(vip="127.0.0.1")}
    fabric.clients = {"h1": Host(), "h2": Host()}
    fabric.probe_mode = "persistent"
    try:
        a = fabric._sample_persistent(1.2)
        time.sleep(0.5)                  # fora da janela: a sonda fica parada
        b = fabric._sample_persistent(1.2)
        assert len(reais) == 2           # abriu UMA vez por host, não a cada janela
        for amostra in (a, b):
            assert set(amostra) == set(fabric.groups[grupo])
            for s in amostra.values():
                n = len(s["transactions"])
                assert 2 <= n <= 4 and s["loss"] == 0.0       # ~1 pedido a cada 0,4 s
                assert 0.19 < s["latency_s"] < 0.6           # o servidor espera 0,2 s
        for h in fabric.groups[grupo]:   # todo pedido feito caiu numa das janelas: nada entre elas
            ini, fim = ler_log((fabric._probe_dir / f"{h}.log").read_text())
            assert len(ini) == len(fim) == len(a[h]["transactions"]) + len(b[h]["transactions"])
    finally:
        fabric._stop_persistent_probes()
    assert all(p.poll() is not None for p in reais)       # saíram sozinhas
    assert fabric._probe_procs is None


def test_modo_invalido(fabric_cls):
    fabric = fabric_cls.__new__(fabric_cls)
    fabric.probe_mode = "outro"
    with pytest.raises(ValueError):
        fabric.sample(1.0)
